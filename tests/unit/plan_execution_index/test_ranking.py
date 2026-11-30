"""Tests for plan ranking.

The ranker this module drives is the repo's own
``mahavishnu/core/task_ordering.py``. These tests are about the
*adapter*: what the engine is fed, and what comes back out.
"""

from __future__ import annotations

from typing import Any

from mahavishnu.core.task_ordering import Priority
from mahavishnu.plan_execution_index.bundles import Bundle, SharedReason
from mahavishnu.plan_execution_index.facts import (
    PlanFacts,
    Provenance,
    facts_from_record,
)
from mahavishnu.plan_execution_index.ranking import (
    RankBasis,
    confidence_for,
    derive_priority,
    rank_plans,
)


def _record(plan_id: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": plan_id,
        "path": f"docs/plans/{plan_id}.md",
        "title": plan_id,
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
        "requirements": [],
        "related_plans": [],
    }
    base.update(overrides)
    return base


def _facts(plan_id: str, **overrides: Any) -> PlanFacts:
    """One plan's facts, built from the record the store hands out."""
    return facts_from_record(_record(plan_id, **overrides), "")


class TestDerivePriority:
    def test_blocking_plan_is_critical(self) -> None:
        facts = _facts("p1")
        assert derive_priority(facts, blocks_count=1) == "critical"

    def test_partial_is_high(self) -> None:
        facts = _facts("p1", status="partial")
        assert derive_priority(facts, blocks_count=0) == "high"

    def test_active_is_medium(self) -> None:
        facts = _facts("p1")
        assert derive_priority(facts, blocks_count=0) == "medium"

    def test_draft_is_low(self) -> None:
        facts = _facts("p1", status="draft")
        assert derive_priority(facts, blocks_count=0) == "low"

    def test_the_rankers_own_vocabulary_is_returned(self) -> None:
        """The enum, not a re-spelled string."""
        assert derive_priority(_facts("p1"), blocks_count=1) is Priority.CRITICAL


class TestRankPlans:
    def test_a_blocking_plan_ranks_first(self) -> None:
        facts = [_facts("blocked"), _facts("blocker")]
        graph = {"blocked": ["blocker"], "blocker": []}
        ranked = rank_plans(facts, graph, [])
        assert ranked[0].plan_id == "blocker"

    def test_orders_are_contiguous_from_one(self) -> None:
        facts = [_facts(f"p{i}") for i in range(4)]
        ranked = rank_plans(facts, {}, [])
        assert [r.recommended_order for r in ranked] == [1, 2, 3, 4]

    # req: REQ-PLANEXEC-008 — Ranking drives the existing TaskOrderer instead of a new ranker
    def test_same_corpus_yields_same_order(self) -> None:
        facts = [_facts(f"p{i}") for i in range(6)]
        first = [r.plan_id for r in rank_plans(facts, {}, [])]
        second = [r.plan_id for r in rank_plans(list(reversed(facts)), {}, [])]
        assert first == second

    def test_order_is_not_distorted_by_uniform_duration(self) -> None:
        """Plans carry no duration; a uniform default must not reorder them."""
        facts = [_facts(f"p{i}") for i in range(4)]
        ranked = rank_plans(facts, {}, [])
        assert len({r.plan_id for r in ranked}) == 4

    def test_every_recommendation_has_a_reason(self) -> None:
        facts = [_facts("p1")]
        ranked = rank_plans(facts, {}, [])
        assert ranked[0].reason
        assert len(ranked[0].reason) < 400

    def test_confidence_basis_is_rule_in_v1(self) -> None:
        facts = [_facts("p1")]
        ranked = rank_plans(facts, {}, [])
        assert ranked[0].confidence_basis is RankBasis.RULE

    def test_bundle_id_is_attached(self) -> None:
        facts = [_facts("p1")]
        bundle = Bundle(
            bundle_id="bundle-abc",
            purpose="together",
            plans=("p1",),
            shared_reasons=(
                SharedReason(
                    reason="declared as related plans",
                    provenance=Provenance.VERIFIED,
                ),
            ),
            confidence=0.9,
        )
        ranked = rank_plans(facts, {}, [bundle])
        assert ranked[0].bundle_id == "bundle-abc"

    def test_empty_corpus_returns_empty_list(self) -> None:
        assert rank_plans([], {}, []) == []


class TestTheAdvisoryPosture:
    def test_nothing_is_ever_auto_routed(self) -> None:
        facts = [_facts(f"p{i}") for i in range(3)]
        for recommendation in rank_plans(facts, {}, []):
            assert recommendation.do_not_auto_route is True

    def test_the_confidence_is_the_rules_own(self) -> None:
        facts = [_facts("p1")]
        assert rank_plans(facts, {}, [])[0].confidence == 1.0

    def test_the_surface_is_left_to_the_index_builder(self) -> None:
        """The ranker has no opinion about where the work should run."""
        facts = [_facts("p1")]
        assert rank_plans(facts, {}, [])[0].execution_surface is None

    def test_the_surface_detail_is_left_to_the_index_builder(self) -> None:
        facts = [_facts("p1")]
        recommendation = rank_plans(facts, {}, [])[0]
        assert recommendation.surface_detail == ""
        assert recommendation.surface_reason == ""


class TestConfidenceIsActionability:
    """Confidence is the probability that the recommendation is usable.

    Not a quality score of the plan -- so a plan nobody can start does
    not publish a full-confidence recommendation.
    """

    def test_a_clean_recommendation_is_fully_confident(self) -> None:
        assert confidence_for(pending_blockers=0, surface_named=True) == 1.0

    def test_a_pending_blocker_halves_it(self) -> None:
        assert confidence_for(pending_blockers=1, surface_named=True) == 0.5

    def test_each_further_blocker_halves_it_again(self) -> None:
        """More blockers, less actionable -- and the number says so."""
        assert confidence_for(pending_blockers=2, surface_named=True) == 0.25
        assert confidence_for(pending_blockers=3, surface_named=True) == 0.125

    def test_an_unnamed_surface_halves_it(self) -> None:
        assert confidence_for(pending_blockers=0, surface_named=False) == 0.5

    def test_the_two_gates_are_independent(self) -> None:
        assert confidence_for(pending_blockers=1, surface_named=False) == 0.25

    def test_the_confidence_is_never_zero_or_more_than_one(self) -> None:
        for blockers in range(5):
            for named in (True, False):
                value = confidence_for(pending_blockers=blockers, surface_named=named)
                assert 0.0 < value <= 1.0

    def test_a_blocked_plan_does_not_publish_one(self) -> None:
        """The minimum the design demands.

        A recommendation for work nobody can start is not an actionable
        recommendation.
        """
        facts = [_facts("blocked"), _facts("blocker")]
        graph = {"blocked": ["blocker"], "blocker": []}
        ranked = {r.plan_id: r for r in rank_plans(facts, graph, [])}
        assert ranked["blocked"].confidence < 1.0
        assert ranked["blocked"].pending_blockers == 1

    def test_an_unblocked_plan_still_publishes_one(self) -> None:
        facts = [_facts("p1")]
        assert rank_plans(facts, {}, [])[0].confidence == 1.0


class TestTheReasonSaysWhatThePlanWaitsOn:
    """The reason is the plan's own, not the engine's constants.

    The engine was given no predictions, so two of its five factors
    were constants: "Blocker probability: 0%" for every plan and
    "Estimated: 8.0h" for every plan. The blocker clause was attached
    to the wrong factor besides -- it predicts the probability that the
    plan blocks OTHERS.
    """

    def test_it_names_the_plans_it_is_blocked_by(self) -> None:
        facts = [_facts("blocked"), _facts("blocker", title="The Blocker")]
        graph = {"blocked": ["blocker"], "blocker": []}
        ranked = {r.plan_id: r for r in rank_plans(facts, graph, [])}
        reason = ranked["blocked"].reason
        assert "blocked by 1 pending plan" in reason
        assert "The Blocker" in reason

    def test_it_counts_the_blockers(self) -> None:
        facts = [_facts("blocked"), _facts("b1"), _facts("b2")]
        graph = {"blocked": ["b1", "b2"], "b1": [], "b2": []}
        ranked = {r.plan_id: r for r in rank_plans(facts, graph, [])}
        assert "blocked by 2 pending plans" in ranked["blocked"].reason

    def test_an_unblocked_plan_says_so(self) -> None:
        facts = [_facts("p1")]
        assert "no pending blockers" in rank_plans(facts, {}, [])[0].reason

    def test_it_never_claims_a_blocker_probability(self) -> None:
        facts = [_facts(f"p{i}") for i in range(4)]
        graph = {"p0": ["p1"], "p1": [], "p2": [], "p3": []}
        for recommendation in rank_plans(facts, graph, []):
            assert "Blocker probability" not in recommendation.reason

    def test_it_never_claims_a_duration(self) -> None:
        facts = [_facts(f"p{i}") for i in range(4)]
        for recommendation in rank_plans(facts, {}, []):
            assert "Estimated:" not in recommendation.reason

    def test_it_still_says_why_the_plan_sits_where_it_does(self) -> None:
        """The engine's own factors survive the pruning."""
        facts = [_facts("p1")]
        assert "Priority" in rank_plans(facts, {}, [])[0].reason

    def test_it_stays_one_readable_line(self) -> None:
        facts = [_facts("blocked"), _facts("b1"), _facts("b2")]
        graph = {"blocked": ["b1", "b2"], "b1": [], "b2": []}
        ranked = {r.plan_id: r for r in rank_plans(facts, graph, [])}
        reason = ranked["blocked"].reason
        assert "\n" not in reason
        assert len(reason) < 400


class TestSignals:
    def test_a_blocker_is_named_with_its_direction(self) -> None:
        """``blocked_by:`` and ``blocks:`` are two different things.

        The plan's NOTE D6 records a transcription that emitted the
        label ``blocks:`` for a plan this one is blocked BY.
        """
        facts = [_facts("blocked"), _facts("blocker")]
        graph = {"blocked": ["blocker"], "blocker": []}
        ranked = {r.plan_id: r for r in rank_plans(facts, graph, [])}
        assert "blocked_by:blocker" in ranked["blocked"].signals
        assert "blocks:blocked" in ranked["blocker"].signals
        assert "blocks:blocker" not in ranked["blocked"].signals
        assert "blocked_by:blocked" not in ranked["blocker"].signals

    def test_the_priority_is_named(self) -> None:
        facts = [_facts("p1")]
        assert "priority:medium" in rank_plans(facts, {}, [])[0].signals

    def test_the_signals_are_sorted(self) -> None:
        facts = [_facts("blocked"), _facts("blocker")]
        graph = {"blocked": ["blocker"], "blocker": []}
        for recommendation in rank_plans(facts, graph, []):
            assert list(recommendation.signals) == sorted(recommendation.signals)

    def test_a_bundle_is_named(self) -> None:
        facts = [_facts("p1")]
        bundle = Bundle(
            bundle_id="bundle-abc",
            purpose="together",
            plans=("p1",),
            shared_reasons=(),
            confidence=0.9,
        )
        assert "bundle:bundle-abc" in rank_plans(facts, {}, [bundle])[0].signals


class TestTheAdapter:
    def test_the_orderer_is_driven_at_module_level(self) -> None:
        """The engine must be imported for the wiring check to see it.

        The plan's §9 clause 3 scans the source for a production
        importer of ``mahavishnu.core.task_ordering``; a function-local
        import does not show up.
        """
        import ast
        from pathlib import Path

        source = Path(__file__).resolve().parents[3] / (
            "mahavishnu/plan_execution_index/ranking.py"
        )
        tree = ast.parse(source.read_text(encoding="utf-8"))
        modules = [
            node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
        ]
        assert "mahavishnu.core.task_ordering" in modules

    def test_a_blocked_plan_ranks_after_its_blocker(self) -> None:
        facts = [_facts("blocked"), _facts("blocker")]
        graph = {"blocked": ["blocker"], "blocker": []}
        ranked = rank_plans(facts, graph, [])
        order = {r.plan_id: r.recommended_order for r in ranked}
        assert order["blocker"] < order["blocked"]

    def test_every_plan_appears_exactly_once(self) -> None:
        facts = [_facts(f"p{i}") for i in range(5)]
        ranked = rank_plans(facts, {}, [])
        assert len(ranked) == 5
        assert len({r.plan_id for r in ranked}) == 5

    def test_the_recommendation_carries_the_plan_s_own_details(self) -> None:
        facts = [_facts("p1", title="A Plan", path="docs/plans/a.md")]
        recommendation = rank_plans(facts, {}, [])[0]
        assert recommendation.title == "A Plan"
        assert recommendation.path == "docs/plans/a.md"
        assert recommendation.status == "active"
