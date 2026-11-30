"""Assemble the advisory execution index.

The index is derived, and it is derived in one direction: the corpus
supplies the facts, the facts supply the blockers, the blockers supply
the graph, the graph and the facts supply the bundles, and the bundles
and the graph supply the order. Each step consumes the previous one's
output, and nothing in the chain dispatches anything.

**The corpus is the caller's to supply.** :func:`build_index` resolves
blockers against a corpus that covers every document the index read --
in scope or not. A shipped plan is out of scope for the ranking but
still in the corpus, so a blocker that has shipped resolves RESOLVED
("satisfied") rather than MISSING ("superseded"). Getting that wrong
does not merely mislabel a row: it un-blocks the dependents of a
finished plan for the wrong reason, and the reader is told the plan was
thrown away when it was merely done.

**The index is advisory.** Every recommendation carries
``do_not_auto_route=True``, and the confidence basis is ``RULE`` for
every one of them. The index recommends a surface; it never routes.

**The confidence is computed, not measured.** It is the probability
that the recommendation is *actionable*, and it is assembled from two
gates -- the surface gate and the blocker gate -- by
:func:`~mahavishnu.plan_execution_index.ranking.confidence_for`. This
module applies the surface gate, because it is the layer that resolves
the surface; the ranker applies the blocker gate. A plan that waits on
work which has not shipped, or a plan whose surface the index could not
name, does not publish ``1.00``.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from mahavishnu.plan_execution_index.bundles import detect_bundles
from mahavishnu.plan_execution_index.dependencies import (
    BlockerState,
    BlockerTarget,
    build_dependency_graph,
    resolve_blocker,
)
from mahavishnu.plan_execution_index.ranking import confidence_for, rank_plans
from mahavishnu.plan_execution_index.scope import normalize_status
from mahavishnu.plan_execution_index.surfaces import recommend_surface

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mahavishnu.plan_execution_index.bundles import Bundle
    from mahavishnu.plan_execution_index.facts import PlanFacts
    from mahavishnu.plan_execution_index.ranking import PlanRecommendation
    from mahavishnu.plan_execution_index.surfaces import SurfaceCatalog

__all__ = [
    "ExecutionIndex",
    "build_index",
]


#: The signal that records a surface the index could not name. The
#: confidence drop it causes is never silent: the signal names it, and
#: the rendered Confidence cell says why in words.
_UNCONFIDENT_SURFACE_SIGNAL: Final[str] = "surface_unconfident"


@dataclass(frozen=True, slots=True)
class ExecutionIndex:
    """The assembled index: the plans, the bundles, and the catalog they
    were resolved against.

    ``generated_at`` is a date (``YYYY-MM-DD``), not a timestamp. It is
    the document's date stamp, not part of any recommendation.
    """

    generated_at: str
    plans: tuple[PlanRecommendation, ...]
    bundles: tuple[Bundle, ...]
    catalog: SurfaceCatalog


def build_index(
    facts: list[PlanFacts],
    *,
    catalog: SurfaceCatalog,
    corpus: Mapping[str, BlockerTarget] | None = None,
    generated_at: str | None = None,
) -> ExecutionIndex:
    """Assemble the advisory index.

    Pure in everything but the date stamp: the same facts, catalog and
    corpus give the same plans, bundles and reasons. Pass
    ``generated_at`` to make the whole value deterministic.

    ``corpus`` is the map every document the index read is keyed by --
    ``<manifest-repo-name>/<path>`` -> what the corpus knows about it.
    It must cover the documents that are **out of scope** as well, or a
    blocker that has shipped reads as MISSING -- "superseded" -- and its
    dependents are un-blocked for the wrong reason. When it is omitted
    the corpus is built from ``facts`` alone, which covers only the
    in-scope plans; the generator passes the full corpus.
    """
    resolved_corpus = corpus if corpus is not None else _corpus_from_facts(facts)

    resolutions = {
        fact.plan_id: [
            resolve_blocker(target, repo=fact.repo, corpus=resolved_corpus)
            for target in fact.blocks_on
        ]
        for fact in facts
    }
    graph = build_dependency_graph(facts, resolutions)

    bundles = detect_bundles(facts, graph)
    ranked = rank_plans(facts, graph, bundles)

    by_id = {fact.plan_id: fact for fact in facts}
    blocker_signals = {
        plan_id: tuple(
            sorted(
                f"blocker:{resolution.state.value}:{resolution.target}"
                for resolution in resolutions_for_plan
            )
        )
        for plan_id, resolutions_for_plan in resolutions.items()
    }
    pending_counts = {
        plan_id: sum(
            1
            for resolution in resolutions_for_plan
            if resolution.state is BlockerState.PENDING
        )
        for plan_id, resolutions_for_plan in resolutions.items()
    }
    plans = tuple(
        _attach_surface(
            recommendation,
            by_id.get(recommendation.plan_id),
            catalog,
            blocker_signals.get(recommendation.plan_id, ()),
            pending_counts.get(recommendation.plan_id, 0),
        )
        for recommendation in ranked
    )

    return ExecutionIndex(
        generated_at=generated_at or datetime.now(tz=UTC).date().isoformat(),
        plans=plans,
        bundles=tuple(bundles),
        catalog=catalog,
    )


def _corpus_from_facts(facts: list[PlanFacts]) -> dict[str, BlockerTarget]:
    """The corpus built from the in-scope plans alone.

    This is the fallback, and it is deliberately partial: it knows only
    the plans that are being ranked. A caller that wants a shipped
    blocker to resolve RESOLVED must pass the full corpus.
    """
    corpus: dict[str, BlockerTarget] = {}
    for fact in facts:
        corpus[f"{fact.repo}/{fact.path}"] = BlockerTarget(
            status=normalize_status(fact.status),
            plan_id=fact.plan_id,
        )
    return corpus


def _attach_surface(
    recommendation: PlanRecommendation,
    fact: PlanFacts | None,
    catalog: SurfaceCatalog,
    blocker_signals: tuple[str, ...] = (),
    pending_blockers: int = 0,
) -> PlanRecommendation:
    """Give the recommendation its surface, and record what that cost.

    The surface rules read the plan's own facts -- its role, its
    requirements, its topic -- so the recommendation is paired back
    with the fact it came from. A recommendation whose fact is missing
    keeps no surface: there is nothing to recommend a surface *for*.

    The surface's **detail** and **reason** travel with the
    recommendation, because they are the two halves of the answer: the
    detail names the concrete pool type or skill, and the reason says
    why that surface was chosen. A surface that names nothing still
    has a reason, and that reason is the only thing the reader has --
    so it is carried too, and the renderer shows it in place of the
    missing detail.

    The confidence is recomputed here, with both of its gates: the
    blocker gate and the surface gate. The ranker applied the blocker
    gate alone, because it has no surface; the index builder is the
    layer that resolves the surface, so it is the layer that applies
    the surface gate. The drop is never silent: it is written into the
    signals, and the rendered Confidence cell says why in words.

    The blocker signals ride along for the same reason. A blocker that
    has shipped and a blocker that no longer exists both leave the plan
    free to start, so neither produces an edge -- but they mean
    opposite things to a reader, and without a trace the index cannot
    tell them apart.
    """
    if fact is None:
        return recommendation

    surface = recommend_surface(fact, catalog)

    signals = list(recommendation.signals)
    signals.extend(blocker_signals)
    if not surface.confident:
        signals.append(_UNCONFIDENT_SURFACE_SIGNAL)

    return replace(
        recommendation,
        execution_surface=surface.surface.value,
        surface_detail=surface.detail,
        surface_reason=surface.reason,
        confidence=confidence_for(
            pending_blockers=pending_blockers,
            surface_named=surface.confident,
        ),
        pending_blockers=pending_blockers,
        signals=tuple(sorted(signals)),
    )
