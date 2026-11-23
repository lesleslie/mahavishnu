"""Tests for bundle detection.

A bundle is a claim that two plans belong in one piece of work. It is
the most expensive thing this index can get wrong: a wrong bundle merges
two plans' work into one execution unit, and a reader has no way to
undo that from the index alone. So the tests are mostly about what must
*not* create a bundle.
"""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.bundles import detect_bundles
from mahavishnu.plan_execution_index.facts import Provenance, facts_from_record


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


class TestDetectBundles:
    def test_related_plans_create_a_bundle(self) -> None:
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2"), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2"}
        assert bundles[0].shared_reasons[0].provenance is Provenance.VERIFIED

    # req: REQ-PLANEXEC-007 — Bundles are formed only from verified shared signals
    def test_advisory_signal_does_not_bundle(self) -> None:
        """The Review Focus case: same file in prose is not a bundle."""
        body = "Touches `mahavishnu/core/app.py`."
        facts = [
            facts_from_record(_record("p1"), body),
            facts_from_record(_record("p2"), body),
        ]
        assert detect_bundles(facts, {}) == []

    def test_shared_blocks_on_target_creates_a_bundle(self) -> None:
        facts = [
            facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
            facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2"}

    def test_shared_implementation_repo_creates_a_bundle(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[{"id": "REQ-B-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1

    def test_unrelated_plans_produce_no_bundle(self) -> None:
        facts = [
            facts_from_record(_record("p1"), ""),
            facts_from_record(_record("p2"), ""),
        ]
        assert detect_bundles(facts, {}) == []

    def test_bundle_id_is_stable_across_runs(self) -> None:
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2"), ""),
        ]
        first = detect_bundles(facts, {})[0].bundle_id
        second = detect_bundles(list(reversed(facts)), {})[0].bundle_id
        assert first == second

    def test_every_bundle_reason_declares_its_provenance(self) -> None:
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2"), ""),
        ]
        for bundle in detect_bundles(facts, {}):
            assert bundle.shared_reasons
            for reason in bundle.shared_reasons:
                assert reason.provenance is Provenance.VERIFIED


class TestWhatMustNotBundle:
    def test_a_plan_never_bundles_with_itself(self) -> None:
        facts = [
            facts_from_record(
                _record("p1", related_plans=["docs/plans/p1.md"]),
                "",
            )
        ]
        assert detect_bundles(facts, {}) == []

    def test_a_related_plan_outside_the_corpus_creates_no_bundle(self) -> None:
        facts = [
            facts_from_record(
                _record("p1", related_plans=["docs/plans/absent.md"]),
                "",
            ),
            facts_from_record(_record("p2"), ""),
        ]
        assert detect_bundles(facts, {}) == []

    def test_a_related_plans_link_is_symmetric(self) -> None:
        """A naming B bundles A and B whether or not B names A."""
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2", related_plans=["docs/plans/p1.md"]), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2"}

    def test_a_repo_qualified_related_plan_resolves(self) -> None:
        """A sibling repo's plan is addressed by the manifest's name."""
        facts = [
            facts_from_record(
                _record("p1", related_plans=["akosha/docs/plans/p2.md"]),
                "",
            ),
            facts_from_record(_record("p2", repo="akosha"), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2"}

    def test_a_plan_is_never_a_bundle_on_its_own(self) -> None:
        facts = [facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), "")]
        assert detect_bundles(facts, {}) == []

    def test_named_symbols_never_bundle(self) -> None:
        """Advisory facts are not evidence, whatever they are."""
        body = "Calls `mahavishnu.core.app.create_app`."
        facts = [
            facts_from_record(_record("p1"), body),
            facts_from_record(_record("p2"), body),
        ]
        assert detect_bundles(facts, {}) == []


class TestBundleShape:
    def test_three_plans_sharing_a_target_are_one_bundle(self) -> None:
        """A bundle is a set, not a pair.

        Three plans waiting on the same thing are one piece of work. Pair
        detection would report three bundles with three ids, and a reader
        could not tell them apart.
        """
        facts = [
            facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
            facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
            facts_from_record(_record("p3", blocks_on=["docs/plans/base.md"]), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2", "p3"}

    def test_grouping_is_transitive(self) -> None:
        """A chain of shared concerns is one piece of work."""
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2", related_plans=["docs/plans/p3.md"]), ""),
            facts_from_record(_record("p3"), ""),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        assert set(bundles[0].plans) == {"p1", "p2", "p3"}

    def test_the_member_set_is_sorted(self) -> None:
        facts = [
            facts_from_record(_record("p2", related_plans=["docs/plans/p1.md"]), ""),
            facts_from_record(_record("p1"), ""),
        ]
        bundle = detect_bundles(facts, {})[0]
        assert list(bundle.plans) == ["p1", "p2"]

    def test_the_bundle_id_is_a_function_of_the_members_only(self) -> None:
        """The same group gets the same id however the links were found."""
        by_link = detect_bundles(
            [
                facts_from_record(
                    _record("p1", related_plans=["docs/plans/p2.md"]), ""
                ),
                facts_from_record(_record("p2"), ""),
            ],
            {},
        )[0]
        by_target = detect_bundles(
            [
                facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
            ],
            {},
        )[0]
        assert by_link.bundle_id == by_target.bundle_id


class TestConfidence:
    def test_the_confidence_is_the_maximum_over_the_signals(self) -> None:
        """Three reasons do not make a bundle certain.

        The sum would saturate every multi-signal bundle at 1.0 and make
        the number meaningless.
        """
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    related_plans=["docs/plans/p2.md"],
                    blocks_on=["docs/plans/base.md"],
                    requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    blocks_on=["docs/plans/base.md"],
                    requirements=[{"id": "REQ-B-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
        ]
        bundle = detect_bundles(facts, {})[0]
        assert bundle.confidence == 0.9
        assert bundle.confidence < 1.0

    def test_a_single_signal_carries_its_own_confidence(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[{"id": "REQ-B-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
        ]
        assert detect_bundles(facts, {})[0].confidence == 0.7

    def test_the_shared_dependency_signal_is_worth_less_than_related_plans(
        self,
    ) -> None:
        facts = [
            facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
            facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
        ]
        assert detect_bundles(facts, {})[0].confidence == 0.8


class TestReasons:
    def test_a_reason_names_what_is_shared(self) -> None:
        """A reason a reader can act on, not a signal key."""
        facts = [
            facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
            facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
        ]
        bundle = detect_bundles(facts, {})[0]
        assert "waiting on the same dependency" in bundle.shared_reasons[0].reason
        assert "docs/plans/base.md" in bundle.shared_reasons[0].reason

    def test_the_reasons_are_distinct(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    related_plans=["docs/plans/p2.md"],
                    blocks_on=["docs/plans/base.md"],
                ),
                "",
            ),
            facts_from_record(
                _record("p2", blocks_on=["docs/plans/base.md"]),
                "",
            ),
        ]
        bundle = detect_bundles(facts, {})[0]
        reasons = [reason.reason for reason in bundle.shared_reasons]
        assert len(reasons) == len(set(reasons))

    def test_the_purpose_is_one_line_naming_the_shared_work(self) -> None:
        facts = [
            facts_from_record(_record("p1", related_plans=["docs/plans/p2.md"]), ""),
            facts_from_record(_record("p2"), ""),
        ]
        bundle = detect_bundles(facts, {})[0]
        assert bundle.purpose
        assert "\n" not in bundle.purpose


class TestTheSiblingRule:
    """A shared implementation repo must be a sibling, not the plan's own.

    Two plans that both implement into their OWN repository are not
    sharing a sibling -- they are two plans in the same place. On the
    live corpus the own-repo value is near-universal, so allowing it
    would merge unrelated work into one execution unit.
    """

    def test_a_shared_own_repo_does_not_bundle(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "mahavishnu"}
                    ],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[
                        {"id": "REQ-B-1", "implementation_repo": "mahavishnu"}
                    ],
                ),
                "",
            ),
        ]
        assert detect_bundles(facts, {}) == []

    def test_a_shared_sibling_repo_does_bundle(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[{"id": "REQ-B-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
        ]
        assert len(detect_bundles(facts, {})) == 1

    def test_the_reason_never_names_the_plans_own_repo(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "mahavishnu"}
                    ],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[{"id": "REQ-B-1", "implementation_repo": "akosha"}],
                ),
                "",
            ),
        ]
        for bundle in detect_bundles(facts, {}):
            for reason in bundle.shared_reasons:
                assert "sibling implementation repo" not in reason.reason
