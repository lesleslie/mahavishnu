"""Tests for execution-surface recommendation."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest

from mahavishnu.plan_execution_index.facts import facts_from_record
from mahavishnu.plan_execution_index.surfaces import (
    ExecutionSurface,
    SurfaceCatalog,
    SurfaceRecommendation,
    _skill_names_in,
    _skill_roots,
    build_surface_catalog,
    recommend_surface,
)

if TYPE_CHECKING:
    from pathlib import Path

_CATALOG = SurfaceCatalog(
    pools=("local",),
    engines=("prefect",),
    skills=("jot-read",),
    agents=("mahavishnu-orchestrator",),
    tools=("mahavishnu_plan_list",),
)


def _record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": "d" * 32,
        "path": "docs/plans/x.md",
        "title": "X",
        "status": "active",
        "role": "implementation",
        "topic": "jot-read",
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


class TestRecommendSurface:
    def test_umbrella_gets_an_engine(self) -> None:
        facts = facts_from_record(_record(role="umbrella", topic="prefect"), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.ENGINE
        assert recommendation.detail in _CATALOG.engines

    def test_plan_without_requirements_gets_a_skill(self) -> None:
        facts = facts_from_record(_record(), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.SKILL

    def test_topic_matches_a_named_skill(self) -> None:
        facts = facts_from_record(_record(topic="jot-read"), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.detail == "jot-read"

    def test_cross_repo_requirements_get_a_pool(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                ]
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.POOL
        assert "2 repositories" in recommendation.reason

    def test_single_repo_requirements_get_a_pool(self) -> None:
        facts = facts_from_record(_record(requirements=[{"id": "REQ-A-1"}]), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.POOL
        assert "single-repo" in recommendation.reason

    def test_empty_category_is_not_confident(self) -> None:
        empty = SurfaceCatalog(pools=(), engines=(), skills=(), agents=(), tools=())
        facts = facts_from_record(_record(), "")
        recommendation = recommend_surface(facts, empty)
        assert recommendation.confident is False
        assert recommendation.detail == ""

    def test_every_recommendation_carries_a_reason(self) -> None:
        facts = facts_from_record(_record(), "")
        assert recommend_surface(facts, _CATALOG).reason


class TestNoArbitraryEntry:
    """A topic that names no entry names no entry.

    The catalog is sorted, so "the first entry" is always the same
    entry -- and the pool registry's first entry is "eval", which
    ``settings/mahavishnu.yaml`` disables. Publishing it as the answer
    sent a reader to a pool that raises ``EvalEngineError`` on spawn.
    """

    def test_a_topic_that_names_nothing_names_no_entry(self) -> None:
        catalog = SurfaceCatalog(
            pools=("alpha", "beta"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="nothing-matches-this", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == ""

    def test_a_topic_that_names_nothing_is_not_confident(self) -> None:
        catalog = SurfaceCatalog(
            pools=("alpha", "beta"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="nothing-matches-this", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).confident is False

    def test_the_rules_surface_survives_a_topic_that_names_nothing(self) -> None:
        """The rule still fired; only the entry is missing."""
        catalog = SurfaceCatalog(
            pools=("alpha", "beta"),
            engines=(),
            skills=("jot-read",),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="nothing-matches-this", requirements=[]), ""
        )
        recommendation = recommend_surface(facts, catalog)
        assert recommendation.surface is ExecutionSurface.SKILL
        assert recommendation.detail == ""

    def test_the_rules_reason_survives_a_topic_that_names_nothing(self) -> None:
        catalog = SurfaceCatalog(
            pools=("alpha", "beta"),
            engines=(),
            skills=("jot-read",),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="nothing-matches-this", requirements=[]), ""
        )
        reason = recommend_surface(facts, catalog).reason
        assert "no declared requirements" in reason
        assert "no live skill entry matches" in reason

    def test_an_empty_topic_names_no_entry(self) -> None:
        catalog = SurfaceCatalog(
            pools=("alpha", "beta"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="", requirements=[{"id": "REQ-A-1"}]), ""
        )
        recommendation = recommend_surface(facts, catalog)
        assert recommendation.detail == ""
        assert recommendation.confident is False


class TestDecisionTable:
    """One test per branch of the table the task pins."""

    def test_umbrella_names_an_engine_and_says_why(self) -> None:
        facts = facts_from_record(_record(role="umbrella", topic="prefect"), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.ENGINE
        assert recommendation.reason == ("aggregates child plans — a durable workflow")
        assert recommendation.confident is True

    def test_no_requirements_names_a_skill_and_says_why(self) -> None:
        facts = facts_from_record(_record(), "")
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.surface is ExecutionSurface.SKILL
        assert recommendation.reason == (
            "no declared requirements — analysis or decomposition"
        )
        assert recommendation.confident is True

    def test_one_repo_is_a_single_repo_implementation(self) -> None:
        facts = facts_from_record(
            _record(
                topic="local",
                requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}],
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.reason == "single-repo implementation"

    def test_three_repos_are_counted_in_the_reason(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "oneiric"},
                    {"id": "REQ-C-1", "implementation_repo": "crackerjack"},
                ]
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert "3 repositories" in recommendation.reason

    def test_the_same_repo_twice_is_one_repository(self) -> None:
        facts = facts_from_record(
            _record(
                topic="local",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha"},
                    {"id": "REQ-B-1", "implementation_repo": "akosha"},
                ],
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.reason == "single-repo implementation"

    def test_a_requirement_without_a_repo_is_not_a_repository(self) -> None:
        facts = facts_from_record(
            _record(
                topic="local",
                requirements=[{"id": "REQ-A-1"}, {"id": "REQ-B-1"}],
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.reason == "single-repo implementation"

    def test_an_empty_engine_category_falls_back_to_pool(self) -> None:
        """No live engine means the index says so instead of inventing one."""
        catalog = SurfaceCatalog(
            pools=("local",),
            engines=(),
            skills=("jot-read",),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(_record(role="umbrella"), "")
        recommendation = recommend_surface(facts, catalog)
        assert recommendation.surface is ExecutionSurface.POOL
        assert recommendation.detail == ""
        assert recommendation.confident is False
        assert recommendation.reason == "no live engine is registered"

    def test_an_empty_skill_category_names_the_skill_category(self) -> None:
        catalog = SurfaceCatalog(
            pools=("local",),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(_record(), "")
        recommendation = recommend_surface(facts, catalog)
        assert recommendation.reason == "no live skill is registered"

    def test_an_empty_pool_category_names_the_pool_category(self) -> None:
        catalog = SurfaceCatalog(
            pools=(),
            engines=(),
            skills=("jot-read",),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(requirements=[{"id": "REQ-A-1", "implementation_repo": "akosha"}]),
            "",
        )
        recommendation = recommend_surface(facts, catalog)
        assert recommendation.reason == "no live pool is registered"
        assert recommendation.surface is ExecutionSurface.POOL
        assert recommendation.confident is False

    def test_an_umbrella_plan_with_no_engine_says_so(self) -> None:
        """The chosen category is empty, so the index names no entry."""
        catalog = SurfaceCatalog(
            pools=("local",),
            engines=(),
            skills=("jot-read",),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(_record(role="umbrella"), "")
        recommendation = recommend_surface(facts, catalog)
        assert recommendation.surface is ExecutionSurface.POOL
        assert recommendation.detail == ""
        assert recommendation.confident is False
        assert recommendation.reason == "no live engine is registered"


class TestTopicMatching:
    def test_an_exact_match_wins_over_the_first_entry(self) -> None:
        catalog = SurfaceCatalog(
            pools=("alpha", "beta"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="beta", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == "beta"

    def test_a_match_is_case_insensitive(self) -> None:
        catalog = SurfaceCatalog(
            pools=("Alpha",),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="alpha", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == "Alpha"

    def test_a_substring_match_names_the_entry(self) -> None:
        catalog = SurfaceCatalog(
            pools=("alpha", "jot-read-notes"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="jot-read", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == "jot-read-notes"

    def test_a_topic_naming_nothing_names_no_entry(self) -> None:
        catalog = SurfaceCatalog(
            pools=("alpha", "beta"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="nothing-matches-this", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == ""

    def test_a_short_entry_does_not_match_inside_an_unrelated_topic(self) -> None:
        """ "pi" is a pool type; "public-api" is not about it."""
        catalog = SurfaceCatalog(
            pools=("alpha", "pi"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="public-api", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == ""


class TestTheTokenBoundaryRule:
    """A substring match must start at a token boundary.

    "eval" is a live pool type, and "fleet-memory-retrieval" contains
    the letters "eval" -- inside "trieval". A plain substring rule
    published that plan against the eval pool, which
    ``settings/mahavishnu.yaml`` disables.
    """

    def test_eval_does_not_match_inside_retrieval(self) -> None:
        catalog = SurfaceCatalog(
            pools=("eval", "mahavishnu"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="fleet-memory-retrieval", requirements=[{"id": "REQ-A-1"}]),
            "",
        )
        recommendation = recommend_surface(facts, catalog)
        assert recommendation.detail == ""
        assert recommendation.confident is False

    def test_a_hyphenated_entry_still_matches_inside_a_longer_topic(self) -> None:
        catalog = SurfaceCatalog(
            pools=("eval", "mahavishnu"),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(
                topic="fleet-memory-eval-quality", requirements=[{"id": "REQ-A-1"}]
            ),
            "",
        )
        assert recommend_surface(facts, catalog).detail == "eval"

    def test_a_match_inside_a_word_is_refused(self) -> None:
        catalog = SurfaceCatalog(
            pools=("eval",),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="retrieval", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == ""

    def test_a_later_boundary_aligned_match_still_counts(self) -> None:
        """Every occurrence is considered, not only the first."""
        catalog = SurfaceCatalog(
            pools=("eval",),
            engines=(),
            skills=(),
            agents=(),
            tools=(),
        )
        facts = facts_from_record(
            _record(topic="xeval eval", requirements=[{"id": "REQ-A-1"}]), ""
        )
        assert recommend_surface(facts, catalog).detail == "eval"


class TestTheRepositoryCount:
    """``implementation_repo`` may name SEVERAL repositories.

    The corpus spells the field as a comma list in nine requirements --
    ``oneiric, akosha, crackerjack, mcp-common, mahavishnu,
    session-buddy`` -- so a value that is not split becomes one
    70-character "repository", and the same work gets a different
    surface depending on how the frontmatter was spelled.
    """

    def test_a_comma_list_counts_as_several_repositories(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {
                        "id": "REQ-A-1",
                        "implementation_repo": (
                            "oneiric, akosha, crackerjack, mcp-common, "
                            "mahavishnu, session-buddy"
                        ),
                    }
                ]
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert "6 repositories" in recommendation.reason

    def test_a_composite_spans_two_repositories_and_says_so(self) -> None:
        facts = facts_from_record(
            _record(
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "crackerjack, mahavishnu"}
                ]
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert "2 repositories" in recommendation.reason

    def test_a_value_that_is_not_a_slug_names_no_repository(self) -> None:
        """``NotRequired[str]`` is a type annotation, not a repository."""
        facts = facts_from_record(
            _record(
                topic="local",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "NotRequired[str]"}
                ],
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.reason == "single-repo implementation"

    def test_a_non_slug_part_is_dropped_and_the_rest_count(self) -> None:
        facts = facts_from_record(
            _record(
                topic="local",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha, NotRequired[str]"}
                ],
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.reason == "single-repo implementation"

    def test_the_same_repository_written_twice_is_one_repository(self) -> None:
        facts = facts_from_record(
            _record(
                topic="local",
                requirements=[
                    {"id": "REQ-A-1", "implementation_repo": "akosha, akosha"}
                ],
            ),
            "",
        )
        recommendation = recommend_surface(facts, _CATALOG)
        assert recommendation.reason == "single-repo implementation"


class TestSurfaceRecommendation:
    def test_the_recommendation_is_frozen(self) -> None:
        facts = facts_from_record(_record(), "")
        recommendation = recommend_surface(facts, _CATALOG)
        field = "detail"
        with pytest.raises(AttributeError):
            setattr(recommendation, field, "other")

    def test_the_recommendation_is_slotted(self) -> None:
        facts = facts_from_record(_record(), "")
        assert not hasattr(recommend_surface(facts, _CATALOG), "__dict__")

    def test_the_recommendation_carries_a_surface(self) -> None:
        facts = facts_from_record(_record(), "")
        assert isinstance(recommend_surface(facts, _CATALOG), SurfaceRecommendation)


class TestExecutionSurface:
    def test_the_enum_has_the_five_pinned_members(self) -> None:
        assert {member.value for member in ExecutionSurface} == {
            "pool",
            "engine",
            "skill",
            "agent",
            "mcp_tool",
        }


class TestBuildSurfaceCatalog:
    # req: REQ-PLANEXEC-009 — Execution surfaces are resolved from the live registries
    def test_catalog_reads_live_registries(self) -> None:
        catalog = build_surface_catalog()
        assert catalog.pools
        assert catalog.tools
        assert all(isinstance(name, str) for name in catalog.pools)

    def test_the_pool_catalog_is_the_live_registry(self) -> None:
        from mahavishnu.pools._registry import list_pool_types

        catalog = build_surface_catalog()
        assert catalog.pools == tuple(sorted(set(list_pool_types())))

    def test_the_tool_catalog_is_the_live_registry(self) -> None:
        from mahavishnu.mcp.tool_versions import TOOL_VERSIONS

        catalog = build_surface_catalog()
        assert catalog.tools == tuple(sorted(TOOL_VERSIONS))

    def test_the_engines_and_agents_are_empty(self) -> None:
        """No pinned synchronous accessor for either; see the module docstring."""
        catalog = build_surface_catalog()
        assert catalog.engines == ()
        assert catalog.agents == ()

    def test_the_skills_are_not_empty(self) -> None:
        """The skill catalog is read from the skills directory, not the registry."""
        catalog = build_surface_catalog()
        assert catalog.skills

    def test_every_skill_name_is_a_directory_with_a_skill_file(self) -> None:
        catalog = build_surface_catalog()
        roots = _skill_roots()
        for name in catalog.skills:
            assert any((root / name / "SKILL.md").is_file() for root in roots)

    def test_the_repository_skills_are_live_entries(self) -> None:
        catalog = build_surface_catalog()
        assert "crackerjack-compliant-code" in catalog.skills

    def test_the_catalog_is_sorted_and_deduplicated(self) -> None:
        catalog = build_surface_catalog()
        for names in (
            catalog.pools,
            catalog.engines,
            catalog.skills,
            catalog.agents,
            catalog.tools,
        ):
            assert list(names) == sorted(set(names))

    def test_a_registry_read_that_raises_leaves_only_that_category_empty(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An unreadable registry must not take the whole catalog down."""
        from mahavishnu.pools import _registry

        def _boom() -> tuple[str, ...]:
            raise RuntimeError("registry unavailable")

        monkeypatch.setattr(_registry, "list_pool_types", _boom)
        catalog = build_surface_catalog()
        assert catalog.pools == ()
        assert catalog.tools
        assert catalog.skills


class TestSkillScan:
    def test_a_directory_with_a_skill_file_is_a_skill(self, tmp_path: Path) -> None:
        (tmp_path / "jot-read").mkdir()
        (tmp_path / "jot-read" / "SKILL.md").write_text("x", encoding="utf-8")
        assert _skill_names_in(tmp_path) == ("jot-read",)

    def test_a_directory_without_a_skill_file_is_not_a_skill(
        self, tmp_path: Path
    ) -> None:
        (tmp_path / "notes").mkdir()
        (tmp_path / "notes" / "README.md").write_text("x", encoding="utf-8")
        assert _skill_names_in(tmp_path) == ()

    def test_a_missing_directory_holds_no_skills(self, tmp_path: Path) -> None:
        assert _skill_names_in(tmp_path / "absent") == ()

    def test_a_loose_file_is_not_a_skill(self, tmp_path: Path) -> None:
        (tmp_path / "SKILL.md").write_text("x", encoding="utf-8")
        assert _skill_names_in(tmp_path) == ()

    def test_the_roots_are_the_repository_and_the_home_directory(self) -> None:
        roots = _skill_roots()
        assert roots
        assert all(root.name == "skills" for root in roots)
