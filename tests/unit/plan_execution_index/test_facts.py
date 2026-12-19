"""Tests for provenance-typed plan facts."""

from __future__ import annotations

from typing import Any

import pytest

from mahavishnu import plan_execution_index
from mahavishnu.plan_execution_index.facts import (
    Authorization,
    PlanFacts,
    Provenance,
    effective_authorization,
    facts_from_record,
)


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
        facts = facts_from_record(_record())
        assert facts.plan_id == "c" * 32
        assert facts.status == "active"
        assert facts.blocks_on == ("docs/plans/y.md",)
        assert facts.related_plans == ("docs/plans/z.md",)
        assert facts.requirements[0]["implementation_repo"] == "akosha"

    # req: REQ-PLANEXEC-004 — Every fact declares its provenance as verified or advisory
    def test_provenance_has_exactly_two_members(self) -> None:
        assert {p.value for p in Provenance} == {"verified", "advisory"}

    def test_missing_requirements_is_not_an_error(self) -> None:
        record = _record()
        del record["requirements"]
        facts = facts_from_record(record)
        assert facts.requirements == ()

    def test_missing_related_plans_is_not_an_error(self) -> None:
        record = _record()
        del record["related_plans"]
        assert facts_from_record(record).related_plans == ()

    def test_missing_blocks_on_is_not_an_error(self) -> None:
        record = _record()
        del record["blocks_on"]
        assert facts_from_record(record).blocks_on == ()

    def test_missing_updated_at_ms_is_zero(self) -> None:
        record = _record()
        del record["updated_at_ms"]
        assert facts_from_record(record).scanned_at_ms == 0

    def test_missing_kind_is_a_plan(self) -> None:
        """An omitted kind means a plan -- the schema's default."""
        record = _record()
        assert "kind" not in record
        assert facts_from_record(record).kind == "plan"

    def test_a_declared_kind_is_carried(self) -> None:
        facts = facts_from_record(_record(kind="spec"))
        assert facts.kind == "spec"

    def test_authorization_defaults_to_no_hold_and_no_declaration(self) -> None:
        facts = facts_from_record(_record())
        assert facts.execution_hold is False
        assert facts.authorization == ""

    def test_execution_hold_and_authorization_are_carried(self) -> None:
        facts = facts_from_record(_record(execution_hold=True, authorization="held"))
        assert facts.execution_hold is True
        assert facts.authorization == "held"

    def test_a_non_boolean_execution_hold_is_not_a_hold(self) -> None:
        facts = facts_from_record(_record(execution_hold="true"))
        assert facts.execution_hold is False


class TestEffectiveAuthorization:
    def test_absent_declaration_is_unspecified_not_authorized(self) -> None:
        assert (
            effective_authorization(execution_hold=False, authorization="")
            is Authorization.UNSPECIFIED
        )

    def test_an_unrecognised_declaration_is_not_a_grant(self) -> None:
        assert (
            effective_authorization(execution_hold=False, authorization="maybe")
            is Authorization.UNSPECIFIED
        )

    def test_a_declared_authorization_is_carried(self) -> None:
        assert (
            effective_authorization(execution_hold=False, authorization="authorized")
            is Authorization.AUTHORIZED
        )
        assert (
            effective_authorization(
                execution_hold=False, authorization="operator_required"
            )
            is Authorization.OPERATOR_REQUIRED
        )

    def test_execution_hold_overrides_any_declaration(self) -> None:
        assert (
            effective_authorization(execution_hold=True, authorization="authorized")
            is Authorization.HELD
        )
        assert (
            effective_authorization(execution_hold=True, authorization="")
            is Authorization.HELD
        )

    def test_a_non_list_requirement_is_an_empty_tuple(self) -> None:
        facts = facts_from_record(_record(requirements="not-a-list"))
        assert facts.requirements == ()

    def test_the_same_record_gives_the_same_facts(self) -> None:
        first = facts_from_record(_record())
        second = facts_from_record(_record())
        assert first == second


class TestTheScanTimestamp:
    """The timestamp is when the walk ran, not a property of the plan.

    It used to arrive as ``updated_at_ms``, which reads like a fact
    about the document. It is carried as ``scanned_at_ms`` instead, so
    no consumer can mistake the moment the corpus was read for the
    moment the plan was written.
    """

    def test_the_record_timestamp_is_carried_as_the_scan_time(self) -> None:
        facts = facts_from_record(_record(updated_at_ms=1700000000000))
        assert facts.scanned_at_ms == 1700000000000

    def test_the_facts_carry_no_field_named_after_an_update(self) -> None:
        assert not hasattr(PlanFacts(), "updated_at_ms")


class TestPlanFacts:
    def test_plan_facts_is_frozen(self) -> None:
        """A frozen record cannot be edited in place."""
        facts = facts_from_record(_record())
        # The name is indirect on purpose: a literal assignment is a type
        # error, and this test wants the runtime refusal.
        field = "status"
        with pytest.raises(AttributeError):
            setattr(facts, field, "shipped")

    def test_plan_facts_is_slotted(self) -> None:
        facts = facts_from_record(_record())
        assert not hasattr(facts, "__dict__")


class TestTheStore:
    """The path decides the store, because the path is what the corpus walked.

    A document under ``docs/feature-tracking/`` is a feature record
    however it is typed, and the feature store's status axis is the
    feature lifecycle rather than the plan lifecycle -- which is why
    the requirement rule has to know which store a plan came from.
    """

    def test_a_feature_tracking_path_is_the_feature_store(self) -> None:
        facts = facts_from_record(_record(path="docs/feature-tracking/x.md"))
        assert facts.store == "feature-tracking"

    def test_a_plans_path_is_the_plans_store(self) -> None:
        facts = facts_from_record(_record(path="docs/plans/x.md"))
        assert facts.store == "plans"

    def test_a_specs_path_is_the_specs_store(self) -> None:
        facts = facts_from_record(_record(path="docs/specs/x.md"))
        assert facts.store == "specs"

    def test_a_path_in_no_known_store_names_no_store(self) -> None:
        facts = facts_from_record(_record(path="docs/adr/x.md"))
        assert facts.store == ""

    def test_a_record_with_no_path_names_no_store(self) -> None:
        record = _record()
        del record["path"]
        assert facts_from_record(record).store == ""

    def test_a_bare_filename_is_not_a_store(self) -> None:
        """The store is a directory, not the document's name."""
        facts = facts_from_record(_record(path="x.md"))
        assert facts.store == ""

    def test_the_store_is_verified_not_advisory(self) -> None:
        """It comes from the record's own path, never from the prose."""
        facts = facts_from_record(
            _record(path="docs/feature-tracking/x.md"),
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
        facts = facts_from_record(_record(repo="https://github.com/lesleslie/x"))
        assert facts.repo == "https://github.com/lesleslie/x"

    def test_an_explicit_repo_name_overrides_the_record(self) -> None:
        facts = facts_from_record(
            _record(repo="https://github.com/lesleslie/mahavishnu"),
            repo="mahavishnu",
        )
        assert facts.repo == "mahavishnu"

    def test_the_manifest_name_is_what_a_target_spells(self) -> None:
        """A sibling repo's target is spelled with the manifest name.

        This is the reason the fact must carry that name: the corpus key
        is ``<manifest-name>/<path>``, so a resolver given anything else
        looks in a namespace that holds nothing.
        """
        facts = facts_from_record(_record(), repo="mahavishnu")
        assert facts.repo == "mahavishnu"
        assert facts.related_plans == ("docs/plans/z.md",)


def test_plan_facts_is_exported_by_the_package() -> None:
    assert plan_execution_index.PlanFacts is PlanFacts
    assert plan_execution_index.Provenance is Provenance
