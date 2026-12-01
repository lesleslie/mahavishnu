"""Tests for the index model.

The index is derived from the corpus, so the tests here are about the
derivation: that every plan that should be in the index is in it, that
every plan gets the requirement it needs, and that the same input
always gives the same output.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

from mahavishnu.plan_execution_index.dependencies import (
    BlockerTarget,
    corpus_from_records,
)
from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.index import ExecutionIndex, build_index
from mahavishnu.plan_execution_index.surfaces import (
    ExecutionSurface,
    recommend_requirement,
)

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mahavishnu.plan_index.types import PlanRecordDict


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": f"Plan {plan_id}",
        "status": "active",
        "role": "implementation",
        "topic": "a-workstream-slug",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [{"id": "REQ-A-1"}],
        "related_plans": [],
    }
    base.update(overrides)
    return base


class TestBuildIndex:
    def test_every_in_scope_plan_appears(self) -> None:
        facts = [
            facts_from_record(_record("p1"), ""),
            facts_from_record(_record("p2"), ""),
        ]
        index = build_index(facts)
        assert {p.plan_id for p in index.plans} == {"p1", "p2"}

    def test_every_plan_gets_a_requirement(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        index = build_index(facts)
        assert index.plans[0].execution_surface is not None
        assert index.plans[0].needs

    def test_index_is_pure(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        first = build_index(facts)
        second = build_index(facts)
        assert [p.plan_id for p in first.plans] == [p.plan_id for p in second.plans]
        assert [p.reason for p in first.plans] == [p.reason for p in second.plans]

    def test_empty_corpus_produces_an_empty_index(self) -> None:
        index = build_index([])
        assert index.plans == ()
        assert index.bundles == ()

    def test_the_order_is_contiguous_from_one(self) -> None:
        facts = [facts_from_record(_record(f"p{i}"), "") for i in range(4)]
        index = build_index(facts)
        orders = [plan.recommended_order for plan in index.plans]
        assert orders == [1, 2, 3, 4]

    def test_the_date_stamp_is_a_date_not_a_timestamp(self) -> None:
        index = build_index([], generated_at="2026-11-23")
        assert index.generated_at == "2026-11-23"

    def test_a_supplied_date_stamp_makes_the_whole_value_deterministic(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        first = build_index(facts, generated_at="2026-11-23")
        second = build_index(facts, generated_at="2026-11-23")
        assert first == second


class TestTheCorpusIsTheCallers:
    """The corpus must cover the documents that are out of scope too.

    A shipped plan is not ranked, but it is still in the corpus. If the
    corpus only held the ranked plans, a blocker that has shipped would
    resolve MISSING -- "superseded" -- and its dependents would be
    un-blocked for the wrong reason.
    """

    def test_a_shipped_blocker_resolves_when_the_corpus_covers_it(self) -> None:
        facts = [
            facts_from_record(
                _record("dependent", blocks_on=["docs/plans/shipped.md"]),
                "",
            ),
        ]
        corpus = corpus_from_records(
            {
                "mahavishnu": [
                    _record("dependent"),
                    _record("shipped", status="shipped"),
                ]
            }
        )
        index = build_index(facts, corpus=corpus)
        plan = index.plans[0]
        assert "blocked_by:" not in " ".join(plan.signals)

    def test_a_shipped_blocker_is_missing_when_the_corpus_omits_it(self) -> None:
        """The fallback corpus knows only the ranked plans.

        So the same blocker reads MISSING rather than RESOLVED. Neither
        blocks, so the order is the same either way -- but the index
        says which happened, and a reader can tell "the work is done"
        from "the plan is gone".
        """
        facts = [
            facts_from_record(
                _record("dependent", blocks_on=["docs/plans/shipped.md"]),
                "",
            ),
        ]
        index = build_index(facts)
        signals = index.plans[0].signals
        assert "blocker:missing:docs/plans/shipped.md" in signals

    def test_a_shipped_blocker_is_resolved_when_the_corpus_covers_it(self) -> None:
        facts = [
            facts_from_record(
                _record("dependent", blocks_on=["docs/plans/shipped.md"]),
                "",
            ),
        ]
        corpus = corpus_from_records(
            {
                "mahavishnu": [
                    _record("dependent"),
                    _record("shipped", status="shipped"),
                ]
            }
        )
        index = build_index(facts, corpus=corpus)
        signals = index.plans[0].signals
        assert "blocker:resolved:docs/plans/shipped.md" in signals
        assert "blocker:missing:docs/plans/shipped.md" not in signals

    def test_a_blocker_leaves_a_trace_even_when_it_does_not_block(self) -> None:
        """A blocker that does not block still says what it did.

        Both a shipped blocker and a superseded one leave the plan free
        to start, so neither produces an edge. Without a trace the index
        could not tell them apart, and "superseded" would read exactly
        like "done".
        """
        facts = [
            facts_from_record(
                _record("dependent", blocks_on=["docs/plans/gone.md"]),
                "",
            ),
        ]
        index = build_index(facts)
        signals = index.plans[0].signals
        assert any(signal.startswith("blocker:") for signal in signals)

    def test_the_corpus_may_be_supplied_directly(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        corpus = {
            "mahavishnu/docs/plans/p1.md": BlockerTarget(
                status="active",
                plan_id="p1",
            )
        }
        index = build_index(facts, corpus=corpus)
        assert len(index.plans) == 1


class TestTheRequirement:
    """Every ranked plan states what kind of work it is, and what it needs."""

    def test_every_plan_gets_one_of_the_five_surfaces(self) -> None:
        facts = [
            facts_from_record(_record(f"p{i}", requirements=[]), "") for i in range(3)
        ]
        index = build_index(facts)
        surfaces = {member.value for member in ExecutionSurface}
        for plan in index.plans:
            assert plan.execution_surface in surfaces

    def test_every_plan_gets_a_needs(self) -> None:
        facts = [
            facts_from_record(_record(f"p{i}", requirements=[]), "") for i in range(3)
        ]
        index = build_index(facts)
        for plan in index.plans:
            assert plan.needs.strip()

    def test_the_index_applies_the_requirement_rule(self) -> None:
        """It does not re-implement it.

        A second copy of the decision table is a second thing to drift,
        and the corpus already showed what two copies of the
        repository-count rule did.
        """
        facts = [facts_from_record(_record("p1", requirements=[]), "")]
        index = build_index(facts)
        requirement = recommend_requirement(facts[0])
        assert index.plans[0].execution_surface == requirement.surface.value
        assert index.plans[0].needs == requirement.needs

    def test_a_plan_with_no_requirements_is_analysed_first(self) -> None:
        facts = [
            facts_from_record(_record("p1", requirements=[]), ""),
        ]
        index = build_index(facts)
        assert index.plans[0].execution_surface == "analysis"
        assert index.plans[0].needs == "analysis or decomposition before implementation"

    def test_a_feature_record_is_a_feature_completion(self) -> None:
        facts = [
            facts_from_record(
                _record("f1", path="docs/feature-tracking/f1.md", status="built"),
                "",
            ),
        ]
        index = build_index(facts)
        assert index.plans[0].execution_surface == "feature completion"
        assert index.plans[0].needs == "complete the wiring and reach adoption"

    def test_a_cross_repo_plan_says_how_many_repositories(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "akosha"},
                        {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                    ],
                ),
                "",
            ),
        ]
        index = build_index(facts)
        assert index.plans[0].execution_surface == "cross-repo orchestration"
        assert index.plans[0].needs == "2-repo coordination + pool routing"

    def test_the_surface_is_the_surface_s_own_value(self) -> None:
        """A string, because the recommendation types it as one."""
        facts = [facts_from_record(_record("p1"), "")]
        index = build_index(facts)
        assert index.plans[0].execution_surface == "single-repo implementation"

    def test_a_topic_that_names_no_entry_no_longer_costs_confidence(self) -> None:
        """The confidence is not capped any more.

        The old rule could not name a surface for a third of the
        corpus, and every one of those rows published at most 0.500
        and a "surface not named" note. The index states a requirement
        now, so the row has nothing to be unsure about.
        """
        facts = [facts_from_record(_record("p1", topic="no-such-surface"), "")]
        index = build_index(facts)
        plan = index.plans[0]
        assert plan.confidence == 1.0
        assert "surface_unconfident" not in plan.signals


class TestTheRequirementReachesTheReader:
    """The surface and the need travel with the recommendation.

    Without them the document says what kind of work a plan is and
    nothing about what to arrange -- and the reader has to re-derive
    the answer by hand.
    """

    def test_the_surface_travels_with_the_recommendation(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        index = build_index(facts)
        assert index.plans[0].execution_surface == "single-repo implementation"

    def test_the_needs_travels_with_the_recommendation(self) -> None:
        facts = [facts_from_record(_record("p1"), "")]
        index = build_index(facts)
        assert index.plans[0].needs == "local worker + repo checkout"

    def test_the_need_is_specific_to_the_plan(self) -> None:
        """Two plans, two different needs -- the column is not a constant."""
        facts = [
            facts_from_record(_record("p1", requirements=[]), ""),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "akosha"},
                        {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                    ],
                ),
                "",
            ),
        ]
        index = build_index(facts)
        needs = {plan.plan_id: plan.needs for plan in index.plans}
        assert needs["p1"] == "analysis or decomposition before implementation"
        assert needs["p2"] == "2-repo coordination + pool routing"


class TestConfidenceIsActionability:
    """Confidence is the probability that the recommendation is usable.

    Not a quality score of the plan -- so a plan nobody can start does
    not publish a full-confidence recommendation.
    """

    def _blocked_index(self) -> ExecutionIndex:
        """An index whose plan waits on a plan that has not shipped."""
        dependent = _record("dependent", blocks_on=["docs/plans/blocker.md"])
        blocker = _record("blocker")
        facts = [
            facts_from_record(dependent, ""),
            facts_from_record(blocker, ""),
        ]
        corpus = corpus_from_records(
            cast(
                "Mapping[str, Sequence[PlanRecordDict]]",
                {"mahavishnu": [dependent, blocker]},
            )
        )
        return build_index(facts, corpus=corpus)

    def test_a_plan_with_a_pending_blocker_does_not_publish_one(self) -> None:
        """The minimum: a blocked plan is not an actionable plan."""
        index = self._blocked_index()
        dependent = next(p for p in index.plans if p.plan_id == "dependent")
        assert dependent.pending_blockers == 1
        assert dependent.confidence < 1.0

    def test_the_blocker_counts_towards_the_confidence(self) -> None:
        index = self._blocked_index()
        dependent = next(p for p in index.plans if p.plan_id == "dependent")
        blocker = next(p for p in index.plans if p.plan_id == "blocker")
        assert dependent.confidence < blocker.confidence

    def test_the_reason_says_the_plan_is_blocked(self) -> None:
        index = self._blocked_index()
        dependent = next(p for p in index.plans if p.plan_id == "dependent")
        assert "blocked by 1 pending plan" in dependent.reason
        assert "Plan blocker" in dependent.reason

    def test_the_reason_never_claims_a_blocker_probability(self) -> None:
        """The constant was not a measurement, and it was the wrong factor.

        The engine was given no predictions, so "Blocker probability:
        0%" was a hard-coded zero -- and it described the probability
        that the plan blocks OTHERS, not the plan's own blockers.
        """
        index = self._blocked_index()
        for plan in index.plans:
            assert "Blocker probability" not in plan.reason

    def test_the_reason_never_claims_a_duration(self) -> None:
        """The engine's duration default was a constant too."""
        index = self._blocked_index()
        for plan in index.plans:
            assert "Estimated:" not in plan.reason


class TestAdvisoryOnly:
    def test_nothing_in_the_index_is_ever_auto_routed(self) -> None:
        facts = [facts_from_record(_record(f"p{i}"), "") for i in range(3)]
        index = build_index(facts)
        for plan in index.plans:
            assert plan.do_not_auto_route is True
