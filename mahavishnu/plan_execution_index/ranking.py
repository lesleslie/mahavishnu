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

What Confidence means
----------------------

The design defines confidence as *"the probability that the
recommendation is actionable, not a quality score of the plan"*
(``docs/specs/2026-11-23-execution-index-design.md``). So it is computed
as a base confidence multiplied by one penalty for each precondition the
recommendation does **not** meet:

- **the plan has no pending blocker** -- a plan that waits on work which
  has not shipped cannot be started, so the recommendation is not
  actionable *now*.

Each unmet precondition halves the confidence. The result is a number in
``(0, 1]`` with a single meaning -- *how likely is this
recommendation to be actionable* -- and every input to it is either a
rule or a fact the corpus states. There is no measurement and no model
in it, which is why the basis is ``RULE`` for every recommendation.

The consequence worth stating plainly: a plan that is blocked does not
publish ``1.00``. A recommendation for work nobody can start is not an
actionable recommendation, and a confidence column that cannot say so
is a column that reads as a quality score -- which is exactly what the
design forbids.

What the document publishes
---------------------------

Score and Confidence are computed from rules, so the rendered document
does not publish them: 46 ranked rows carried five distinct Score
values and Confidence ``1.000`` on 45 of them, and a reader reasonably
read a column of numbers as a ranking of importance. The document now
publishes the **Class** -- the priority band the plan's status maps to
-- and the **Blockers** count, which is a fact about the corpus.

The served envelope keeps ``score`` and ``confidence`` and gains
``priority_class`` and ``pending_blockers`` beside them. An envelope
field is a contract: dropping one breaks every consumer that reads it,
and a number that is honestly labelled in a payload is not the same
thing as a number printed in a table where it reads as a measurement.

What the Reason says
--------------------

The engine's own ``reasoning`` string is not used verbatim. The engine
was given no ``predictions``, so two of its five factors are
**constants**: ``blocker_risk`` reads "Blocker probability: 0%" for
every plan, and ``duration`` reads "Estimated: 8.0h" for every plan.
Publishing a constant as though it were measured is worse than
publishing nothing, and the blocker-probability clause is attached to
the wrong factor besides -- it predicts the probability that the plan
blocks *others*, not the plan's own blockers.

So the reason is composed here, from the engine's surviving factors
plus one plan-specific clause that says what the plan is waiting on and
names the plans it waits on.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final

from mahavishnu.core.task_ordering import OrderingStrategy, Priority, TaskOrderer
from mahavishnu.plan_execution_index.dependencies import (
    BlockerResolution,
    BlockerState,
    blocking_plans,
)
from mahavishnu.plan_execution_index.facts import (
    Authorization,
    effective_authorization,
)
from mahavishnu.plan_execution_index.scope import normalize_status

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mahavishnu.plan_execution_index.bundles import Bundle
    from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "PlanRecommendation",
    "RankBasis",
    "confidence_for",
    "derive_priority",
    "rank_plans",
]


class RankBasis(StrEnum):
    """What the recommendation's confidence rests on.

    RULE -- it rests on the rules in this module, the engine they
    drive, and the corpus facts those rules read. Every recommendation
    in v1 is RULE: the number is computed, not measured.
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
    layer that applies the requirement rule; it is ``None`` here because
    the ranker has no opinion about it. The same goes for ``needs`` (the
    capability a reader must supply) -- it comes from the requirement
    rules, which live above this module.

    ``pending_blockers`` is the number of PENDING blockers the plan
    waits on. It is the reason the confidence is not ``1.00``, and the
    reason names them.

    ``score`` and ``confidence`` are **retained for the served
    envelope only**. They are functions of rules, not measurements, so
    the rendered document does not publish them; a consumer that
    already reads them off the MCP payload keeps working, because
    removing a field from a served envelope breaks every consumer that
    reads it. ``priority_class`` and ``pending_blockers`` are what the
    document publishes instead -- a class is a named band, and a
    blocker count is a fact about the corpus.
    """

    plan_id: str
    path: str
    title: str
    status: str
    recommended_order: int
    bundle_id: str | None
    execution_surface: str | None
    needs: str
    score: float
    confidence: float
    confidence_basis: RankBasis
    priority_class: str
    reason: str
    signals: tuple[str, ...]
    pending_blockers: int
    authorization: Authorization
    execution_hold: bool
    do_not_auto_route: bool


#: The confidence a recommendation starts from: the rules applied
#: cleanly, and every precondition they check is met.
_RULE_CONFIDENCE: Final[float] = 1.0

#: What one unmet precondition costs. The recommendation is half as
#: likely to be actionable for each reason it might not be.
_UNMET_PRECONDITION_PENALTY: Final[float] = 0.5

#: The engine's factors whose reason is a constant when the engine is
#: given no predictions: ``blocker_risk`` reads "Blocker probability:
#: 0%" and ``duration`` reads "Estimated: 8.0h" for every plan. Neither
#: is a measurement, so neither is published.
_CONSTANT_FACTORS: Final[frozenset[str]] = frozenset({"blocker_risk", "duration"})

#: The engine's factor that counts blockers. The plan-specific clause
#: below says the same thing and names the plans, so this one is
#: dropped rather than repeated.
_BLOCKER_FACTOR: Final[str] = "dependencies"


# Implements: REQ-EXECIDX-005
def confidence_for(*, pending_blockers: int) -> float:
    """The probability that the recommendation is actionable.

    Not a quality score of the plan -- see the module docstring. The
    base confidence is ``1.00`` and each unmet precondition halves it:

    - ``pending_blockers`` -- each PENDING blocker the plan waits on is
      a reason it cannot be started today.

    The result is always in ``(0, 1]``.

    There is one gate, not two. Until 2026-11-30 the second was the
    surface gate: a recommendation whose surface the index could not
    name was half as actionable, because it did not say where the work
    should run. The index now states the *requirement* every time, so
    that gate has nothing left to measure.
    """
    confidence = _RULE_CONFIDENCE
    if pending_blockers > 0:
        confidence *= _UNMET_PRECONDITION_PENALTY**pending_blockers
    return confidence


# Implements: REQ-EXECIDX-004
def derive_priority(facts: PlanFacts, *, blocks_count: int) -> Priority:
    """Map a plan onto the ranker's priority vocabulary.

    Returns a ``mahavishnu.core.task_ordering.Priority`` member -- not a
    raw string -- so the ranker's vocabulary is named rather than
    re-spelled: CRITICAL when the plan blocks other work, HIGH when it is
    partially implemented (finish what was started), MEDIUM when it is
    active, LOW when it is a draft.

    ``blocks_count`` is the number of plans this plan blocks, counted in
    plan ids -- the same identity space the dependency graph uses.

    The status read here is the **mapped** lifecycle value, not the
    record's raw one. A feature record carries ``status: built``, which
    is not a lifecycle value at all; the scope table maps it to
    ``partial``, and a feature that is built but not adopted is
    partly-delivered work -- the HIGH band -- not a draft. Reading the
    raw status would score every feature row LOW.
    """
    if blocks_count > 0:
        return Priority.CRITICAL
    status = normalize_status(facts.status)
    if status == "partial":
        return Priority.HIGH
    if status == "active":
        return Priority.MEDIUM
    return Priority.LOW


def rank_plans(
    facts: list[PlanFacts],
    graph: Mapping[str, list[str]],
    bundles: Sequence[Bundle],
    resolutions: Mapping[str, list[BlockerResolution]] | None = None,
) -> list[PlanRecommendation]:
    """Order the plans using the existing ``TaskOrderer``.

    The orderer consumes plain dicts, so plan records are adapted to
    its shape rather than the ranker being rewritten. ``confidence_basis``
    is always ``RULE`` in v1.

    The confidence here is the rules' own -- the blocker gate applied.
    The index builder recomputes it once it has stated the requirement;
    the two agree because both call :func:`confidence_for`.

    ``resolutions`` carries what the plan waits on. The graph cannot:
    it is closed over the ranked set, because an edge to a plan outside
    it would strand the ranker's topological sort. So the *count* that
    drives the confidence, and the Reason's clause that names the
    blockers, both come from the resolutions -- otherwise a row could
    say "no pending blockers" in its Reason while its Confidence cell
    says "1 pending blocker".
    """
    if not facts:
        return []

    ordered = sorted(facts, key=lambda fact: (fact.repo, fact.path))
    blocking = blocking_plans(graph)
    bundle_of = _bundle_of(bundles)
    titles = {fact.plan_id: fact.title for fact in ordered}

    # One priority per plan, read once. The engine's input, the Signals
    # column and the published ``priority_class`` are the same answer,
    # so they are computed once rather than three times from the same
    # facts -- a fourth call could only agree, and a disagreement would
    # be invisible.
    priority_of = {
        fact.plan_id: derive_priority(
            fact, blocks_count=len(blocking.get(fact.plan_id, ()))
        )
        for fact in ordered
    }

    tasks: list[dict[str, object]] = []
    for fact in ordered:
        tasks.append(
            {
                "id": fact.plan_id,
                "depends_on": list(graph.get(fact.plan_id, ())),
                "priority": priority_of[fact.plan_id].value,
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
        blockers = tuple(graph.get(fact.plan_id, ()))
        # The resolutions are the complete answer when they are given:
        # every PENDING target, ranked or not. The graph is a subset of
        # them -- it holds only the edges the ranker's topological sort
        # can see -- so it is the fallback for a caller that has no
        # resolutions at all.
        pending = (
            _pending_blocker_ids(fact.plan_id, resolutions)
            if resolutions is not None
            else blockers
        )
        signals = _signals(
            fact,
            blockers=blockers,
            blocks=blocking.get(fact.plan_id, ()),
            priority=priority_of[fact.plan_id],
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
                needs="",
                score=recommendation.score,
                confidence=confidence_for(pending_blockers=len(pending)),
                confidence_basis=RankBasis.RULE,
                priority_class=priority_of[fact.plan_id].value,
                reason=_compose_reason(
                    recommendation,
                    blockers=pending,
                    titles=titles,
                ),
                signals=signals,
                pending_blockers=len(pending),
                authorization=effective_authorization(
                    execution_hold=fact.execution_hold,
                    authorization=fact.authorization,
                ),
                execution_hold=fact.execution_hold,
                do_not_auto_route=True,
            )
        )
    return recommendations


def _pending_blocker_ids(
    plan_id: str,
    resolutions: Mapping[str, list[BlockerResolution]] | None,
) -> tuple[str, ...]:
    """The plans this one is waiting on, read from the resolutions.

    The graph is closed over the ranked set -- an edge to a plan outside
    it would strand the ranker's topological sort -- so the graph cannot
    say what a plan waits on when the thing it waits on is not itself
    ranked. The resolutions can: they carry every ``blocks_on`` target,
    in scope or not.

    So the count that drives the confidence comes from here, and so does
    the Reason's clause. A row must not say "no pending blockers" in
    one column and "1 pending blocker" in the next.

    Every PENDING resolution carries a plan id -- a target that does
    not resolve to a plan is EXTERNAL, not PENDING -- so the ids here
    and the pending count agree by construction.
    """
    if not resolutions:
        return ()
    seen: list[str] = []
    for resolution in resolutions.get(plan_id, []):
        if resolution.state is not BlockerState.PENDING:
            continue
        target = resolution.plan_id
        if target is None or target in seen:
            continue
        seen.append(target)
    return tuple(seen)


def _compose_reason(
    recommendation: Any,
    *,
    blockers: Sequence[str],
    titles: Mapping[str, str],
) -> str:
    """The one line that explains the plan's place in the order.

    Two parts, in this order:

    - the plan-specific clause -- what the plan is waiting on, naming
      the plans it waits on, so a reader knows *why* it sits where it
      does rather than being told a constant;
    - the engine's surviving factors, which are the ones that are not
      constants (see ``_CONSTANT_FACTORS``) and are not the blocker
      count, which the plan-specific clause already says.

    The engine's own strategy label is kept as a prefix: it names the
    strategy that produced the order, which is worth a reader knowing.
    """
    clauses = [_blocked_clause(blockers, titles)]
    clauses.extend(_engine_clauses(recommendation))
    return f"{_strategy_prefix(recommendation)}{'; '.join(clauses)}"


def _blocked_clause(
    blockers: Sequence[str],
    titles: Mapping[str, str],
) -> str:
    """What the plan is waiting on, and on whom.

    The names are the blockers' own titles, so a reader can find them
    without decoding a plan id. A blocker with no title -- it is not a
    ranked plan -- falls back to its id, which is opaque but honest.
    """
    if not blockers:
        return "no pending blockers"
    names = ", ".join(titles.get(blocker, blocker) for blocker in blockers)
    plural = "s" if len(blockers) != 1 else ""
    return (
        f"blocked by {len(blockers)} pending plan{plural}: {names} "
        "— it cannot start until they ship"
    )


def _engine_clauses(recommendation: Any) -> list[str]:
    """The engine's factor reasons that are not constants.

    The engine sorts its factors by score and keeps the top three
    above a threshold. That filtering is not applied here: the factors
    are read in the engine's own order and the two constant ones are
    dropped, which is what leaves a reason a reader can act on.
    """
    clauses: list[str] = []
    for factor in recommendation.factors:
        name = str(factor.get("name", ""))
        if name in _CONSTANT_FACTORS or name == _BLOCKER_FACTOR:
            continue
        reason = factor.get("reason")
        if isinstance(reason, str) and reason:
            clauses.append(reason)
    return clauses


def _strategy_prefix(recommendation: Any) -> str:
    """The engine's strategy label, e.g. ``[dependency-respecting]``."""
    reasoning = str(getattr(recommendation, "reasoning", ""))
    head, separator, _ = reasoning.partition("] ")
    if not separator or not head.startswith("["):
        return ""
    return f"{head}] "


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
