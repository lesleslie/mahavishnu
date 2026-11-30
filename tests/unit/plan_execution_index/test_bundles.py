"""Tests for bundle detection.

A bundle is a claim that two plans belong in one piece of work. It is
the most expensive thing this index can get wrong: a wrong bundle merges
two plans' work into one execution unit, and a reader has no way to
undo that from the index alone. So the tests are mostly about what must
*not* create a bundle.
"""

from __future__ import annotations

from typing import Any

from mahavishnu.plan_execution_index.bundles import (
    detect_bundles,
    implementation_repos,
)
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

    def test_the_bundle_id_is_a_function_of_what_the_bundle_shares(self) -> None:
        """Two bundles that share different things are different bundles.

        The id is built from what the members SHARE, so a bundle formed
        by a related-plan link and a bundle formed by a shared dependency
        are two different pieces of work, and they get two different ids.
        """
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
        assert by_link.bundle_id != by_target.bundle_id


class TestTheBundleIdentity:
    """A bundle is identified by what it shares, not by who is in it.

    A bundle's membership may legitimately change: a third plan that
    waits on the same dependency belongs in the same piece of work. The
    old id was a hash of the member set, so that change renamed the
    bundle and churned every row that carried the id.
    """

    def test_adding_a_plan_to_a_bundle_keeps_the_bundle_id(self) -> None:
        """The third plan joins through the same shared dependency."""
        two = detect_bundles(
            [
                facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
            ],
            {},
        )[0]
        three = detect_bundles(
            [
                facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p3", blocks_on=["docs/plans/base.md"]), ""),
            ],
            {},
        )[0]
        assert three.plans == ("p1", "p2", "p3")
        assert three.bundle_id == two.bundle_id

    def test_an_unrelated_plan_does_not_change_the_bundle_id(self) -> None:
        """A plan that joins no bundle leaves the bundle's id alone."""
        alone = detect_bundles(
            [
                facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
            ],
            {},
        )[0]
        with_outsider = detect_bundles(
            [
                facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p9"), ""),
            ],
            {},
        )[0]
        assert with_outsider.bundle_id == alone.bundle_id

    def test_two_bundles_that_share_the_same_signal_get_different_ids(self) -> None:
        """The shared thing, not the KIND of shared thing, identifies them.

        Two bundles may both be formed by a shared dependency. They
        never share the same dependency -- if they did, the union-find
        would have merged them into one bundle -- so their ids differ.
        """
        bundles = detect_bundles(
            [
                facts_from_record(_record("p1", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p2", blocks_on=["docs/plans/base.md"]), ""),
                facts_from_record(_record("p3", blocks_on=["docs/plans/other.md"]), ""),
                facts_from_record(_record("p4", blocks_on=["docs/plans/other.md"]), ""),
            ],
            {},
        )
        assert len(bundles) == 2
        assert len({bundle.bundle_id for bundle in bundles}) == 2


class TestImplementationRepos:
    """The one implementation of the ``implementation_repo`` rule.

    It used to be duplicated -- once here and once in ``surfaces.py`` --
    and the copies had drifted into different behaviour, which is how a
    70-character composite came to be counted as one repository.
    """

    def test_a_single_repository_is_one_repository(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}],
            ),
            "",
        )
        assert implementation_repos(facts) == ("akosha",)

    def test_a_comma_list_is_split(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {
                        "id": "REQ-A-1",
                        "implementation_repo": (
                            "oneiric, akosha, crackerjack, mcp-common, "
                            "mahavishnu, session-buddy"
                        ),
                    }
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == (
            "akosha",
            "crackerjack",
            "mahavishnu",
            "mcp-common",
            "oneiric",
            "session-buddy",
        )

    def test_each_part_is_stripped(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "  akosha , oneiric  "}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ("akosha", "oneiric")

    def test_empty_parts_are_dropped(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha, , oneiric,"}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ("akosha", "oneiric")

    def test_the_same_repository_twice_is_one_repository(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha, akosha"}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ("akosha",)

    def test_a_requirement_without_a_repo_names_none(self) -> None:
        facts = facts_from_record(_record("p1", requirements=[{"id": "REQ-A-1"}]), "")
        assert implementation_repos(facts) == ()

    def test_a_value_that_is_not_a_slug_names_none(self) -> None:
        """``NotRequired[str]`` is a type annotation, not a repository."""
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "NotRequired[str]"}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ()

    def test_a_value_with_a_path_separator_names_none(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha/docs/plans"}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ()

    def test_the_result_is_sorted(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "oneiric, akosha"}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ("akosha", "oneiric")


class TestTheCompositeRepository:
    """``implementation_repo`` may name SEVERAL repositories.

    The corpus spells the field as a comma list -- nine requirements
    carry ``oneiric, akosha, crackerjack, mcp-common, mahavishnu,
    session-buddy`` -- so a value that is not split becomes one
    70-character "repository", and the plan's own repository rides in
    inside the composite and is published as a "sibling".
    """

    def test_a_composite_names_several_repositories(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "akosha, oneiric"}
                    ],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[
                        {"id": "REQ-B-1", "implementation_repo": "akosha, oneiric"}
                    ],
                ),
                "",
            ),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        reason = bundles[0].shared_reasons[0].reason
        assert "akosha" in reason
        assert "oneiric" in reason

    def test_the_composite_is_split_into_several_repositories(self) -> None:
        """The split is in the DATA, not only in the rendered reason."""
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha, oneiric"}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ("akosha", "oneiric")

    def test_a_composite_names_no_repository_when_no_part_is_a_slug(self) -> None:
        facts = facts_from_record(
            _record(
                "p1",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "NotRequired[str]"}
                ],
            ),
            "",
        )
        assert implementation_repos(facts) == ()

    def test_a_composite_that_names_only_the_own_repo_does_not_bundle(self) -> None:
        """The sibling rule works on a composite too.

        Before the split, the composite never equalled the plan's own
        repository, so the plan's own repository was published as a
        "sibling" -- the exact false claim the plan's own note D25 was
        written to close.
        """
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[
                        {
                            "id": "REQ-A-1",
                            "implementation_repo": "mahavishnu, mahavishnu",
                        }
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

    def test_the_reason_never_names_the_plans_own_repo_from_a_composite(self) -> None:
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[
                        {
                            "id": "REQ-A-1",
                            "implementation_repo": "akosha, mahavishnu",
                        }
                    ],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[
                        {
                            "id": "REQ-B-1",
                            "implementation_repo": "akosha, mahavishnu",
                        }
                    ],
                ),
                "",
            ),
        ]
        bundles = detect_bundles(facts, {})
        assert len(bundles) == 1
        for reason in bundles[0].shared_reasons:
            assert "mahavishnu" not in reason.reason

    def test_a_value_that_is_not_a_slug_names_no_repository(self) -> None:
        """``NotRequired[str]`` is a type annotation, not a repository."""
        facts = [
            facts_from_record(
                _record(
                    "p1",
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "NotRequired[str]"}
                    ],
                ),
                "",
            ),
            facts_from_record(
                _record(
                    "p2",
                    requirements=[
                        {"id": "REQ-B-1", "implementation_repo": "NotRequired[str]"}
                    ],
                ),
                "",
            ),
        ]
        assert detect_bundles(facts, {}) == []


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
