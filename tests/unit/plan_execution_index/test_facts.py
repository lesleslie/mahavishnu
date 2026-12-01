"""Tests for provenance-typed plan facts."""

from __future__ import annotations

from typing import Any

import pytest

from mahavishnu import plan_execution_index
from mahavishnu.plan_execution_index.facts import (
    PlanFacts,
    Provenance,
    advisory_paths,
    advisory_symbols,
    facts_from_record,
)

_BODY = """
# Some Plan

Touches `mahavishnu/core/app.py` and `mahavishnu/core/config.py`.
Calls `mahavishnu.core.app.create_app` and `Config.validate`.
"""


def _record(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "plan_id": "c" * 32,
        "path": "docs/plans/x.md",
        "title": "Some Plan",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": ["docs/plans/y.md"],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 1700000000000,
        "requirements": [{"id": "REQ-X-001", "implementation_repo": "akosha"}],
        "related_plans": ["docs/plans/z.md"],
    }
    base.update(overrides)
    return base


class TestFactsFromRecord:
    def test_verified_facts_come_from_the_record(self) -> None:
        facts = facts_from_record(_record(), _BODY)
        assert facts.plan_id == "c" * 32
        assert facts.status == "active"
        assert facts.blocks_on == ("docs/plans/y.md",)
        assert facts.related_plans == ("docs/plans/z.md",)
        assert facts.requirements[0]["implementation_repo"] == "akosha"

    def test_advisory_facts_are_scraped_from_the_body(self) -> None:
        facts = facts_from_record(_record(), _BODY)
        assert "mahavishnu/core/app.py" in facts.named_files
        assert "mahavishnu/core/config.py" in facts.named_files

    # req: REQ-PLANEXEC-004 — Every fact declares its provenance as verified or advisory
    def test_provenance_has_exactly_two_members(self) -> None:
        assert {p.value for p in Provenance} == {"verified", "advisory"}

    def test_missing_requirements_is_not_an_error(self) -> None:
        record = _record()
        del record["requirements"]
        facts = facts_from_record(record, "")
        assert facts.requirements == ()
        assert facts.named_files == ()

    def test_missing_related_plans_is_not_an_error(self) -> None:
        record = _record()
        del record["related_plans"]
        assert facts_from_record(record, "").related_plans == ()

    def test_missing_blocks_on_is_not_an_error(self) -> None:
        record = _record()
        del record["blocks_on"]
        assert facts_from_record(record, "").blocks_on == ()

    def test_missing_updated_at_ms_is_zero(self) -> None:
        record = _record()
        del record["updated_at_ms"]
        assert facts_from_record(record, "").updated_at_ms == 0

    def test_missing_kind_is_a_plan(self) -> None:
        """An omitted kind means a plan -- the schema's default."""
        record = _record()
        assert "kind" not in record
        assert facts_from_record(record, "").kind == "plan"

    def test_a_declared_kind_is_carried(self) -> None:
        facts = facts_from_record(_record(kind="spec"), "")
        assert facts.kind == "spec"

    def test_a_non_list_requirement_is_an_empty_tuple(self) -> None:
        facts = facts_from_record(_record(requirements="not-a-list"), "")
        assert facts.requirements == ()

    def test_the_same_record_and_body_give_the_same_facts(self) -> None:
        first = facts_from_record(_record(), _BODY)
        second = facts_from_record(_record(), _BODY)
        assert first == second


class TestPlanFacts:
    def test_plan_facts_is_frozen(self) -> None:
        """A frozen record cannot be edited in place."""
        facts = facts_from_record(_record(), _BODY)
        # The name is indirect on purpose: a literal assignment is a type
        # error, and this test wants the runtime refusal.
        field = "status"
        with pytest.raises(AttributeError):
            setattr(facts, field, "shipped")

    def test_plan_facts_is_slotted(self) -> None:
        facts = facts_from_record(_record(), _BODY)
        assert not hasattr(facts, "__dict__")


class TestTheStore:
    """The path decides the store, because the path is what the corpus walked.

    A document under ``docs/feature-tracking/`` is a feature record
    however it is typed, and the feature store's status axis is the
    feature lifecycle rather than the plan lifecycle -- which is why
    the requirement rule has to know which store a plan came from.
    """

    def test_a_feature_tracking_path_is_the_feature_store(self) -> None:
        facts = facts_from_record(_record(path="docs/feature-tracking/x.md"), "")
        assert facts.store == "feature-tracking"

    def test_a_plans_path_is_the_plans_store(self) -> None:
        facts = facts_from_record(_record(path="docs/plans/x.md"), "")
        assert facts.store == "plans"

    def test_a_specs_path_is_the_specs_store(self) -> None:
        facts = facts_from_record(_record(path="docs/specs/x.md"), "")
        assert facts.store == "specs"

    def test_a_path_in_no_known_store_names_no_store(self) -> None:
        facts = facts_from_record(_record(path="docs/adr/x.md"), "")
        assert facts.store == ""

    def test_a_record_with_no_path_names_no_store(self) -> None:
        record = _record()
        del record["path"]
        assert facts_from_record(record, "").store == ""

    def test_a_bare_filename_is_not_a_store(self) -> None:
        """The store is a directory, not the document's name."""
        facts = facts_from_record(_record(path="x.md"), "")
        assert facts.store == ""

    def test_the_store_is_verified_not_advisory(self) -> None:
        """It comes from the record's own path, never from the prose."""
        facts = facts_from_record(
            _record(path="docs/feature-tracking/x.md"),
            "See `docs/plans/other.md` for the plan this grew out of.",
        )
        assert facts.store == "feature-tracking"

    def test_a_plan_facts_carries_no_store_by_default(self) -> None:
        assert PlanFacts().store == ""


class TestRepoNamespace:
    """The repo name a fact carries is the manifest's, not the store's.

    The store's ``repo`` field is a git remote URL, and it has to stay
    one: the plan id is derived from it, so changing it would mint new
    ids for every plan in the fleet. The corpus, on the other hand, names
    a plan by the ecosystem manifest's repo name, because that is how a
    ``blocks_on`` or ``related_plans`` target spells a sibling repo's
    plan. Two namespaces, two jobs.
    """

    def test_the_record_repo_is_kept_when_no_name_is_given(self) -> None:
        facts = facts_from_record(_record(repo="https://github.com/lesleslie/x"), "")
        assert facts.repo == "https://github.com/lesleslie/x"

    def test_an_explicit_repo_name_overrides_the_record(self) -> None:
        facts = facts_from_record(
            _record(repo="https://github.com/lesleslie/mahavishnu"),
            "",
            repo="mahavishnu",
        )
        assert facts.repo == "mahavishnu"

    def test_the_manifest_name_is_what_a_target_spells(self) -> None:
        """A sibling repo's target is spelled with the manifest name.

        This is the reason the fact must carry that name: the corpus key
        is ``<manifest-name>/<path>``, so a resolver given anything else
        looks in a namespace that holds nothing.
        """
        facts = facts_from_record(_record(), "", repo="mahavishnu")
        assert facts.repo == "mahavishnu"
        assert facts.related_plans == ("docs/plans/z.md",)


class TestAdvisoryExtraction:
    def test_advisory_paths_ignores_non_paths(self) -> None:
        paths = advisory_paths("Mentions `README` and `docs/plans/x.md`")
        assert paths == ("docs/plans/x.md",)

    def test_advisory_symbols_need_a_dotted_name(self) -> None:
        symbols = advisory_symbols("Calls `create_app` and `Config.validate`")
        assert "Config.validate" in symbols
        assert "create_app" not in symbols

    def test_extraction_is_deterministic(self) -> None:
        assert advisory_paths(_BODY) == advisory_paths(_BODY)
        assert advisory_symbols(_BODY) == advisory_symbols(_BODY)

    def test_advisory_paths_are_sorted_and_deduplicated(self) -> None:
        body = "See `b/b.py` and `a/a.py` and `b/b.py` again."
        assert advisory_paths(body) == ("a/a.py", "b/b.py")

    def test_advisory_symbols_are_sorted_and_deduplicated(self) -> None:
        body = "Calls `b.b` and `a.a` and `b.b` again."
        assert advisory_symbols(body) == ("a.a", "b.b")

    def test_a_file_name_is_not_a_symbol(self) -> None:
        """`app.py` is dotted, but it is a file, not a symbol."""
        assert advisory_symbols("Touches `app.py` and `a/app.py`") == ()

    def test_a_url_is_not_a_repo_relative_path(self) -> None:
        body = "See `https://example.com/docs/x.md`"
        assert advisory_paths(body) == ()

    def test_a_command_is_not_a_repo_relative_path(self) -> None:
        """A span that holds a whole command is not one path."""
        body = "Run `.venv/bin/python scripts/audit_plan_index.py`"
        assert advisory_paths(body) == ()

    def test_an_empty_body_yields_nothing(self) -> None:
        assert advisory_paths("") == ()
        assert advisory_symbols("") == ()


def test_plan_facts_is_exported_by_the_package() -> None:
    assert plan_execution_index.PlanFacts is PlanFacts
    assert plan_execution_index.Provenance is Provenance
