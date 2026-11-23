"""Order the open plans using the ranking engine the repo already has.

**This module does not implement a ranker.**
``mahavishnu/core/task_ordering.py`` is a complete, tested ranking engine
that nothing in the repository imported -- only its own test did. This
module adapts plan records to the dict shape that engine already
consumes and drives it. A fourth ranking path would be a worse answer
than either reusing the engine or deleting it.

The adapter's job is narrow and it is worth being precise about it:

- The engine speaks **id-space**: ``task["id"]``, ``task["depends_on"]``.
  So the plan records are adapted into that vocabulary and the engine
  sees nothing but ids.
- The engine skips the deadline factor when a task carries no deadline,
  and defaults duration and blocker probability uniformly. Plans carry
  neither, so the task dict carries exactly ``id``, ``depends_on`` and
  ``priority`` -- and neither of the two absent factors can distort the
  order.
- The engine seeds its topological queue in input order and sorts it
  stably, so equal-scoring plans keep the order they arrived in. The
  facts are therefore sorted by ``(repo, path)`` before they reach it:
  without that sort the same corpus in a different input order would
  produce a different ranking. The sort is part of the ranking
  contract, not a cosmetic pre-step.

**This is advisory.** ``do_not_auto_route`` is ``True`` for every
recommendation, and ``confidence_basis`` is ``RULE`` for every one of
them: there is no model arbitration layer yet, because the Oneiric
``decision`` adapter does not exist.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from mahavishnu.core.task_ordering import OrderingStrategy, Priority, TaskOrderer

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mahavishnu.plan_execution_index.bundles import Bundle
    from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "PlanRecommendation",
    "RankBasis",
    "derive_priority",
    "rank_plans",
]


class RankBasis(StrEnum):
    """What the recommendation's confidence rests on.

    RULE -- it rests on the rules in this module and the engine it
    drives. Every recommendation in v1 is RULE.
    MODEL -- it rests on a model arbitration layer. None exists yet.
    MIXED -- it rests on both.
    """

    RULE = "rule"
    MODEL = "model"
    MIXED = "mixed"


@dataclass(frozen=True, slots=True)
class PlanRecommendation:
    """One plan's place in the advisory order.

    ``execution_surface`` is filled in by the index builder, which is the
    layer that reads the live registries; it is ``None`` here because the
    ranker has no opinion about it.
    """

    plan_id: str
    path: str
    title: str
    status: str
    recommended_order: int
    bundle_id: str | None
    execution_surface: str | None
    score: float
    confidence: float
    confidence_basis: RankBasis
    reason: str
    signals: tuple[str, ...]
    do_not_auto_route: bool


#: The confidence every recommendation carries in v1. The rules are
#: deterministic, so a rule-based recommendation is as confident as the
#: rules it applied -- and nothing more.
_RULE_CONFIDENCE: Final[float] = 1.0


def derive_priority(facts: PlanFacts, *, blocks_count: int) -> Priority:
    """Map a plan onto the ranker's priority vocabulary.

    Returns a ``mahavishnu.core.task_ordering.Priority`` member -- not a
    raw string -- so the ranker's vocabulary is named rather than
    re-spelled: CRITICAL when the plan blocks other work, HIGH when it is
    partially implemented (finish what was started), MEDIUM when it is
    active, LOW when it is a draft.

    ``blocks_count`` is the number of plans this plan blocks, counted in
    plan ids -- the same identity space the dependency graph uses.
    """
    if blocks_count > 0:
        return Priority.CRITICAL
    if facts.status == "partial":
        return Priority.HIGH
    if facts.status == "active":
        return Priority.MEDIUM
    return Priority.LOW


def rank_plans(
    facts: list[PlanFacts],
    graph: Mapping[str, list[str]],
    bundles: Sequence[Bundle],
) -> list[PlanRecommendation]:
    """Order the plans using the existing ``TaskOrderer``.

    The orderer consumes plain dicts, so plan records are adapted to
    its shape rather than the ranker being rewritten. ``confidence_basis``
    is always ``RULE`` in v1.
    """
    if not facts:
        return []

    ordered = sorted(facts, key=lambda fact: (fact.repo, fact.path))
    blocking = _blocking_plans(graph)
    bundle_of = _bundle_of(bundles)

    tasks: list[dict[str, object]] = []
    for fact in ordered:
        blocks_count = len(blocking.get(fact.plan_id, ()))
        priority = derive_priority(fact, blocks_count=blocks_count)
        tasks.append(
            {
                "id": fact.plan_id,
                "depends_on": list(graph.get(fact.plan_id, ())),
                "priority": priority.value,
            }
        )

    result = TaskOrderer().order_tasks(
        tasks,
        strategy=OrderingStrategy.DEPENDENCY_AWARE,
    )
    by_id = {fact.plan_id: fact for fact in ordered}

    recommendations: list[PlanRecommendation] = []
    for recommendation in result.recommendations:
        fact = by_id.get(recommendation.task_id)
        if fact is None:
            continue
        bundle_id = bundle_of.get(fact.plan_id)
        signals = _signals(
            fact,
            blockers=graph.get(fact.plan_id, ()),
            blocks=blocking.get(fact.plan_id, ()),
            priority=derive_priority(
                fact, blocks_count=len(blocking.get(fact.plan_id, ()))
            ),
            bundle_id=bundle_id,
        )
        recommendations.append(
            PlanRecommendation(
                plan_id=fact.plan_id,
                path=fact.path,
                title=fact.title,
                status=fact.status,
                recommended_order=recommendation.recommended_position + 1,
                bundle_id=bundle_id,
                execution_surface=None,
                score=recommendation.score,
                confidence=_RULE_CONFIDENCE,
                confidence_basis=RankBasis.RULE,
                reason=recommendation.reasoning,
                signals=signals,
                do_not_auto_route=True,
            )
        )
    return recommendations


def _blocking_plans(graph: Mapping[str, list[str]]) -> dict[str, list[str]]:
    """Invert the graph: plan_id -> the plan_ids it blocks."""
    inverse: dict[str, list[str]] = {}
    for plan_id, blockers in graph.items():
        for blocker in blockers:
            inverse.setdefault(blocker, []).append(plan_id)
    return inverse


def _bundle_of(bundles: Sequence[Bundle]) -> dict[str, str]:
    """The bundle each plan belongs to, if any.

    The bundles are disjoint -- they are connected components -- so a
    plan is in at most one. The bundle id is sorted so that a caller
    passing bundles in a different order still gets the same answer.
    """
    membership: dict[str, str] = {}
    for bundle in sorted(bundles, key=lambda bundle: bundle.bundle_id):
        for plan_id in bundle.plans:
            membership.setdefault(plan_id, bundle.bundle_id)
    return membership


def _signals(
    fact: PlanFacts,
    *,
    blockers: Sequence[str],
    blocks: Sequence[str],
    priority: Priority,
    bundle_id: str | None,
) -> tuple[str, ...]:
    """The signals that produced the recommendation.

    Two labels, two directions: ``blocked_by:`` names a plan this one
    waits on, ``blocks:`` names a plan this one blocks. Conflating them
    is the mistake the plan's NOTE D6 records.
    """
    signals: set[str] = set()
    signals.update(f"blocked_by:{blocker}" for blocker in blockers)
    signals.update(f"blocks:{blocked}" for blocked in blocks)
    signals.add(f"priority:{priority.value}")
    if bundle_id is not None:
        signals.add(f"bundle:{bundle_id}")
    return tuple(sorted(signals))
