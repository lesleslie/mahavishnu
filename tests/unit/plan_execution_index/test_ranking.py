"""Tests for plan ranking.

The ranker this module drives is the repo's own
``mahavishnu/core/task_ordering.py``. These tests are about the
*adapter*: what the engine is fed, and what comes back out.
"""

from __future__ import annotations

from typing import Any

from mahavishnu.core.task_ordering import Priority
from mahavishnu.plan_execution_index.bundles import Bundle, SharedReason
from mahavishnu.plan_execution_index.dependencies import BlockerResolution, BlockerState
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
    return facts_from_record(_record(plan_id, **overrides))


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

    def test_a_built_feature_is_high(self) -> None:
        """``built`` is the feature lifecycle, and it maps to ``partial``.

        A feature that is built but not adopted is partly-delivered
        work -- the HIGH band. Reading the raw status instead of the
        mapped one would score every feature row LOW, and the ranking
        would put the nearly-finished work at the bottom.
        """
        facts = _facts("p1", status="built")
        assert derive_priority(facts, blocks_count=0) is Priority.HIGH

    def test_a_deferred_feature_is_low(self) -> None:
        """``deferred`` maps to ``draft``, so it is the LOW band."""
        facts = _facts("p1", status="deferred")
        assert derive_priority(facts, blocks_count=0) is Priority.LOW

    def test_the_rankers_own_vocabulary_is_returned(self) -> None:
        """The enum, not a re-spelled string."""
        assert derive_priority(_facts("p1"), blocks_count=1) is Priority.CRITICAL


class TestTheReasonAndTheConfidenceAgree:
    """A row must not contradict itself.

    The confidence and the Reason come from the same question --
    "what does this plan wait on" -- so they have to be answered from
    the same place. The confidence is no longer a cell in the rendered
    table, but it is still a field on the row the envelope carries, and
    the row still has to agree with itself. The graph cannot answer it
    alone: it is closed over the ranked set, because an edge to a plan
    outside it would strand the ranker's topological sort. The
    resolutions carry every ``blocks_on`` target, in scope or not.
    """

    def test_a_blocker_outside_the_ranked_set_still_counts(self) -> None:
        """A plan waiting on an unranked plan is still waiting on it."""
        facts = [_facts("waiter")]
        # The graph has no edge: the blocker is not a ranked plan, so
        # the graph cannot hold it.
        graph = {"waiter": []}
        resolutions = {
            "waiter": [
                BlockerResolution(
                    target="docs/plans/out-of-scope.md",
                    state=BlockerState.PENDING,
                    detail="target status is 'draft': not shipped, so it blocks",
                    plan_id="out-of-scope",
                )
            ]
        }

        ranked = rank_plans(facts, graph, [], resolutions)

        assert len(ranked) == 1
        row = ranked[0]
        assert row.pending_blockers == 1
        assert row.confidence == 0.5
        assert "no pending blockers" not in row.reason
        assert "1 pending plan" in row.reason

    def test_a_shipped_blocker_does_not_count(self) -> None:
        """A blocker that has shipped is not a blocker."""
        facts = [_facts("waiter")]
        resolutions = {
            "waiter": [
                BlockerResolution(
                    target="docs/plans/shipped.md",
                    state=BlockerState.RESOLVED,
                    detail="target status is 'complete': shipped",
                    plan_id="shipped",
                )
            ]
        }

        row = rank_plans(facts, {"waiter": []}, [], resolutions)[0]

        assert row.pending_blockers == 0
        assert row.confidence == 1.0
        assert "no pending blockers" in row.reason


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
        """The ranker has no opinion about what kind of work this is."""
        facts = [_facts("p1")]
        assert rank_plans(facts, {}, [])[0].execution_surface is None

    def test_the_needs_is_left_to_the_index_builder(self) -> None:
        """Nor about what a reader has to supply to do it.

        The requirement rules live above this module, so the ranker
        states no need of its own and the index builder fills it in.
        """
        facts = [_facts("p1")]
        assert rank_plans(facts, {}, [])[0].needs == ""


class TestConfidenceIsActionability:
    """Confidence is the probability that the recommendation is usable.

    Not a quality score of the plan -- so a plan nobody can start does
    not publish a full-confidence recommendation.

    There is one gate. Until 2026-11-30 there were two: the index used
    to halve the confidence of any recommendation whose surface it
    could not name. It now states the requirement every time, so that
    gate had nothing left to measure.
    """

    def test_a_clean_recommendation_is_fully_confident(self) -> None:
        assert confidence_for(pending_blockers=0) == 1.0

    def test_a_pending_blocker_halves_it(self) -> None:
        assert confidence_for(pending_blockers=1) == 0.5

    def test_each_further_blocker_halves_it_again(self) -> None:
        """More blockers, less actionable -- and the number says so."""
        assert confidence_for(pending_blockers=2) == 0.25
        assert confidence_for(pending_blockers=3) == 0.125

    def test_the_confidence_is_never_zero_or_more_than_one(self) -> None:
        for blockers in range(5):
            value = confidence_for(pending_blockers=blockers)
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

    def test_the_published_class_is_the_priority_the_engine_was_fed(self) -> None:
        """The document publishes a named band, not a number.

        ``priority_class`` is the same ``Priority`` the engine ranked on,
        so a reader of the table and a reader of the payload cannot be
        shown two different bands for one plan.
        """
        facts = [_facts("p1")]
        recommendation = rank_plans(facts, {}, [])[0]
        assert recommendation.priority_class == "medium"
        assert f"priority:{recommendation.priority_class}" in recommendation.signals

    def test_a_plan_that_blocks_others_publishes_the_critical_band(self) -> None:
        facts = [_facts("blocked"), _facts("blocker")]
        graph = {"blocked": ["blocker"], "blocker": []}
        ranked = {row.plan_id: row for row in rank_plans(facts, graph, [])}
        assert ranked["blocker"].priority_class == "critical"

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
