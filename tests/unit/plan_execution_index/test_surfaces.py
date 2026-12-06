"""Tests for the requirement rule.

The index states two things about a plan: what kind of work it is
(the **surface**) and what a reader has to supply to do it (the
**needs**). Both come from the plan's own facts -- its store, its
role, its declared requirements -- and from nothing else.

The rule this file pins replaced one that named a live registry entry
-- a pool type, a skill, an MCP tool -- by substring-matching the
plan's ``topic:`` against the catalogues. That never worked, and it
could not have: the corpus carries 231 distinct ``topic:`` values
while the catalogues hold 43 skill names, 6 pool types and 180 MCP
tool names, and a workstream slug is not a surface name. The index
answered a third of the corpus with "no live pool entry matches this
plan's topic" and capped every row's confidence at 0.500.

So the tests here are about the **decision table** and about its
**order**. The order is part of the contract, not an accident of the
code: a feature record carries neither ``requirements:`` nor
``topic:``, so read top-to-bottom it would land on the analysis
branch and tell the reader that a partly built feature needs
analysing.
"""

from __future__ import annotations

from typing import Any

import pytest

from mahavishnu.plan_execution_index.bundles import implementation_repos
from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.surfaces import (
    ExecutionSurface,
    Requirement,
    recommend_requirement,
)


def _record(**overrides: Any) -> dict[str, Any]:
    """A plan record, as the store hands it out."""
    base: dict[str, Any] = {
        "plan_id": "d" * 32,
        "path": "docs/plans/x.md",
        "title": "X",
        "status": "active",
        "role": "implementation",
        "topic": "a-workstream-slug",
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


def _feature_record(**overrides: Any) -> dict[str, Any]:
    """A feature record: the feature store, and the feature lifecycle.

    A feature record carries neither ``requirements:`` nor ``topic:``
    -- that is the shape of the document, not an omission in this
    test, and it is the reason the feature branch has to be read
    first.
    """
    base: dict[str, Any] = {
        "path": "docs/feature-tracking/x.md",
        "status": "built",
        "requirements": [],
    }
    base.update(overrides)
    record = _record(**base)
    record.pop("topic", None)
    return record


class TestTheDecisionTable:
    def test_every_branch_states_its_surface_and_its_needs(self) -> None:
        """One pass over the table, and the exact words each branch uses.

        The ``needs`` strings are the contract. "2-repo coordination +
        pool routing" tells a reader what to arrange; "cross-repo
        orchestration" tells them what kind of thing this is. Neither
        one implies the other, so both are pinned.
        """
        cases: tuple[tuple[dict[str, Any], ExecutionSurface, str], ...] = (
            (
                _feature_record(),
                ExecutionSurface.FEATURE_COMPLETION,
                "complete the wiring and reach adoption",
            ),
            (
                _record(role="umbrella"),
                ExecutionSurface.UMBRELLA,
                "durable workflow spanning the child plans",
            ),
            (
                _record(requirements=[]),
                ExecutionSurface.ANALYSIS,
                "analysis or decomposition before implementation",
            ),
            (
                _record(
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "akosha"},
                        {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                    ]
                ),
                ExecutionSurface.CROSS_REPO,
                "2-repo coordination + pool routing",
            ),
            (
                _record(
                    requirements=[
                        {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    ]
                ),
                ExecutionSurface.SINGLE_REPO,
                "local worker + repo checkout",
            ),
        )
        for record, surface, needs in cases:
            requirement = recommend_requirement(facts_from_record(record))
            assert requirement.surface is surface, record["path"]
            assert requirement.needs == needs, record["path"]


class TestTheFeatureBranch:
    def test_a_deferred_feature_says_reconsider_not_resolve_a_dependency(
        self,
    ) -> None:
        """A deferral is a choice, not a block.

        ``docs/feature-tracking/2026-07-11-ultracode-tier2-parking-lot.md``
        says so in its own text -- "these are deliberately deferred,
        not blocked" -- and carries reconsideration triggers instead of
        a dependency. A requirement that said "resolve the named
        dependency" would state something false about it.
        """
        facts = facts_from_record(_feature_record(status="deferred"))
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.FEATURE_COMPLETION
        assert "reconsider the deferral" in requirement.needs
        assert "dependency" not in requirement.needs.lower()

    def test_a_built_feature_says_finish_the_wiring(self) -> None:
        """``built`` is not ``adopted``: the rest of the work is still there."""
        facts = facts_from_record(_feature_record(status="built"))
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.FEATURE_COMPLETION
        assert requirement.needs == "complete the wiring and reach adoption"

    def test_a_feature_row_is_not_misread_as_analysis(self) -> None:
        """The feature branch is evaluated first, and it has to be.

        A feature record carries no ``requirements:`` and no ``topic:``,
        so read top-to-bottom it lands on the analysis branch -- and
        the index tells the reader that a partly built feature needs
        analysing before it can be implemented.
        """
        record = _feature_record()
        assert not record["requirements"]
        assert "topic" not in record
        facts = facts_from_record(record)
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.FEATURE_COMPLETION
        assert requirement.surface is not ExecutionSurface.ANALYSIS

    def test_the_feature_branch_beats_the_umbrella_branch(self) -> None:
        """Order is part of the contract, not an accident of the code."""
        facts = facts_from_record(_feature_record(role="umbrella"))
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.FEATURE_COMPLETION

    def test_the_feature_branch_beats_the_cross_repo_branch(self) -> None:
        facts = facts_from_record(
            _feature_record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                ]
            ),
        )
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.FEATURE_COMPLETION


class TestTheBranchOrder:
    def test_the_umbrella_branch_beats_the_analysis_branch(self) -> None:
        """An umbrella with no requirements is still an umbrella.

        The umbrella row is above the analysis row because an umbrella
        aggregates child plans, and a plan with no requirements of its
        own is exactly what an umbrella looks like.
        """
        facts = facts_from_record(_record(role="umbrella", requirements=[]))
        assert recommend_requirement(facts).surface is ExecutionSurface.UMBRELLA

    def test_the_umbrella_branch_beats_the_cross_repo_branch(self) -> None:
        facts = facts_from_record(
            _record(
                role="umbrella",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                ],
            ),
        )
        assert recommend_requirement(facts).surface is ExecutionSurface.UMBRELLA

    def test_the_analysis_branch_beats_the_cross_repo_branch(self) -> None:
        """A plan with no requirements names no repositories either."""
        facts = facts_from_record(_record(requirements=[]))
        assert recommend_requirement(facts).surface is ExecutionSurface.ANALYSIS


class TestTheRepositoryCount:
    """``implementation_repo`` may name SEVERAL repositories.

    The corpus spells the field as a comma list in nine requirements,
    so a value that is not split becomes one 70-character
    "repository" -- and the same work gets a different surface
    depending on how the frontmatter was spelled.
    """

    def test_three_repositories_are_counted_in_the_needs(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                    {"id": "REQ-C-1", "implementation_repo": "crackerjack"},
                ]
            ),
        )
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.CROSS_REPO
        assert requirement.needs == "3-repo coordination + pool routing"

    def test_a_comma_list_counts_as_several_repositories(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {
                        "id": "REQ-A-1",
                        "implementation_repo": "crackerjack, mahavishnu",
                    }
                ]
            ),
        )
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.CROSS_REPO
        assert requirement.needs == "2-repo coordination + pool routing"

    def test_the_same_repository_twice_is_one_repository(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "akosha"},
                ]
            ),
        )
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.SINGLE_REPO
        assert requirement.needs == "local worker + repo checkout"

    def test_a_requirement_without_a_repository_names_none(self) -> None:
        """``NotRequired[str]`` is a type annotation, not a repository."""
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1"},
                    {"id": "REQ-B-1", "implementation_repo": "akosha"},
                ]
            ),
        )
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.SINGLE_REPO
        assert requirement.needs == "local worker + repo checkout"


class TestEveryNameCounts:
    """Every name in ``implementation_repo`` counts as a repository.

    A plan may carry a *description* in that field, deliberately, because
    naming the real repository would publish a name the plan exists to
    withhold. Nothing in the corpus can tell a description from a
    repository name, so the count treats every name as a repository: a
    count that under-reports coordination is worse than one that
    over-reports it.

    The count deliberately does not consult the ecosystem manifest. The
    manifest is git-ignored, so it exists only on the machines that
    carry it, and a count read from it would make the tracked document
    differ per machine -- the one thing a tracked index must not do.
    """

    _DESCRIPTION = "private-product"

    def _facts(self) -> Any:
        return facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "mahavishnu"},
                    {"id": "REQ-B-1", "implementation_repo": "fastblocks"},
                    {"id": "REQ-C-1", "implementation_repo": self._DESCRIPTION},
                ]
            ),
        )

    def test_a_description_counts_as_a_repository(self) -> None:
        """A name the manifest does not know still names something to coordinate with.

        The plan that withholds a repository's name withholds the NAME,
        not the repository: the work still crosses a repository
        boundary, and saying it does not would under-report it.
        """
        requirement = recommend_requirement(self._facts())
        assert requirement.needs == "3-repo coordination + pool routing"

    def test_the_bundle_set_still_names_the_target(self) -> None:
        """The repo set names the target whatever the count says.

        A plan and its sibling both targeting the same description is a
        shared signal, and the bundle that forms on it is still true.
        """
        assert self._DESCRIPTION in implementation_repos(self._facts())

    def test_a_plan_naming_only_a_description_is_single_repo(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": self._DESCRIPTION},
                ]
            ),
        )
        requirement = recommend_requirement(facts)
        assert requirement.surface is ExecutionSurface.SINGLE_REPO
        assert requirement.needs == "local worker + repo checkout"


class TestTheTopicNoLongerDecides:
    """The topic is not read any more.

    The old rule substring-matched it against the live registries. The
    corpus carries 231 distinct ``topic:`` values while the
    catalogues hold 43 skill names, 6 pool types and 180 MCP tool
    names -- and a workstream slug is not a surface name.
    """

    def test_the_topic_does_not_change_the_surface(self) -> None:
        named = facts_from_record(_record(topic="jot-read"))
        anonymous = facts_from_record(_record(topic=""))
        assert recommend_requirement(named) == recommend_requirement(anonymous)

    def test_the_needs_never_name_the_topic(self) -> None:
        facts = facts_from_record(_record(topic="jot-read"))
        assert "jot-read" not in recommend_requirement(facts).needs

    def test_the_needs_never_name_a_registry_entry(self) -> None:
        """The index states a requirement; it does not name an entry.

        Naming a pool type, a skill or an MCP tool is the reader's
        choice -- the reader is the one who knows what is running.
        """
        facts = facts_from_record(_record(topic="jot-read"))
        needs = recommend_requirement(facts).needs.lower()
        for entry in ("jot-read", "pool type", "mcp tool", "skill"):
            assert entry not in needs


class TestRequirement:
    def test_the_requirement_is_frozen(self) -> None:
        facts = facts_from_record(_record())
        requirement = recommend_requirement(facts)
        field = "needs"
        with pytest.raises(AttributeError):
            setattr(requirement, field, "something else")

    def test_the_requirement_is_slotted(self) -> None:
        facts = facts_from_record(_record())
        assert not hasattr(recommend_requirement(facts), "__dict__")

    def test_every_branch_carries_both_halves(self) -> None:
        """A surface without a need, or a need without a surface, is half an answer."""
        records = (
            _feature_record(),
            _record(role="umbrella"),
            _record(requirements=[]),
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                ]
            ),
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                ]
            ),
        )
        surfaces = set(ExecutionSurface)
        for record in records:
            requirement = recommend_requirement(facts_from_record(record))
            assert isinstance(requirement, Requirement)
            assert requirement.surface in surfaces
            assert requirement.needs.strip()


class TestExecutionSurface:
    def test_the_enum_has_the_five_pinned_members(self) -> None:
        assert {member.value for member in ExecutionSurface} == {
            "cross-repo orchestration",
            "single-repo implementation",
            "analysis",
            "umbrella workflow",
            "feature completion",
        }
