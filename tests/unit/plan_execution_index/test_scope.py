"""Tests for the corpus inclusion table."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from mahavishnu import plan_execution_index
from mahavishnu.plan_execution_index.scope import (
    FEATURE_TRACKING_MAP,
    UNRESOLVED_STATUS_MARKERS,
    ScopeDecision,
    UnmappedStatusError,
    is_in_scope,
    normalize_status,
    scope_or_raise,
    scope_outcome,
)

if TYPE_CHECKING:
    from mahavishnu.plan_index.types import PlanRecordDict


def _record(**overrides: object) -> dict[str, object]:
    base: dict[str, object] = {
        "plan_id": "a" * 32,
        "path": "docs/plans/x.md",
        "title": "X",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
    }
    base.update(overrides)
    return base


def _store_record() -> PlanRecordDict:
    """The shape the live plan_index store hands out."""
    record: PlanRecordDict = {
        "plan_id": "a" * 32,
        "path": "docs/plans/x.md",
        "title": "X",
        "status": "active",
        "role": "implementation",
        "topic": "t",
        "date": "2026-11-23",
        "last_reviewed": "2026-11-23",
        "blocks_on": [],
        "sha": "0" * 40,
        "repo": "mahavishnu",
        "updated_at_ms": 0,
    }
    return record


def test_package_exports_the_public_surface() -> None:
    assert plan_execution_index.ScopeDecision is ScopeDecision
    assert plan_execution_index.is_in_scope is is_in_scope
    assert plan_execution_index.normalize_status is normalize_status


def test_consumes_the_live_store_record_shape() -> None:
    """The table takes the plan_index store's record as-is."""
    assert is_in_scope(_store_record()) is ScopeDecision.INCLUDE


class TestNormalizeStatus:
    def test_lifecycle_values_pass_through(self) -> None:
        for value in ("draft", "active", "partial", "shipped", "complete"):
            assert normalize_status(value) == value

    # req: REQ-PLANEXEC-002 — The feature-tracking status vocabulary maps onto the plan lifecycle
    def test_feature_tracking_vocabulary_maps(self) -> None:
        assert FEATURE_TRACKING_MAP == {
            "built": "partial",
            "wired": "complete",
            "adopted": "shipped",
            "deferred": "draft",
        }
        assert normalize_status("built") == "partial"
        assert normalize_status("wired") == "complete"
        assert normalize_status("adopted") == "shipped"
        assert normalize_status("deferred") == "draft"

    def test_unfilled_placeholder_needs_evidence(self) -> None:
        assert "<built|wired|adopted>" in UNRESOLVED_STATUS_MARKERS
        assert normalize_status("<built|wired|adopted>") is None

    def test_unknown_status_needs_evidence(self) -> None:
        assert normalize_status("in-progress") is None

    def test_empty_status_needs_evidence(self) -> None:
        assert normalize_status("") is None

    def test_normalize_status_never_raises(self) -> None:
        for value in ("", "   ", "<built|wired|adopted>", "nonsense", "Built"):
            assert normalize_status(value) is None or isinstance(
                normalize_status(value), str
            )


class TestIsInScope:
    # req: REQ-PLANEXEC-001 — Corpus inclusion is an explicit function of status, role and kind
    def test_open_plan_is_included(self) -> None:
        assert (
            is_in_scope(_record(status="active", role="implementation"))
            is ScopeDecision.INCLUDE
        )

    def test_draft_and_partial_plans_are_included(self) -> None:
        assert is_in_scope(_record(status="draft")) is ScopeDecision.INCLUDE
        assert is_in_scope(_record(status="partial")) is ScopeDecision.INCLUDE

    def test_canonical_plan_is_included(self) -> None:
        assert (
            is_in_scope(_record(status="partial", role="canonical"))
            is ScopeDecision.INCLUDE
        )

    def test_umbrella_is_included(self) -> None:
        assert (
            is_in_scope(_record(status="active", role="umbrella"))
            is ScopeDecision.INCLUDE
        )

    def test_finished_plans_are_excluded(self) -> None:
        assert is_in_scope(_record(status="shipped")) is ScopeDecision.EXCLUDE
        assert is_in_scope(_record(status="complete")) is ScopeDecision.EXCLUDE

    def test_historical_and_superseded_are_excluded(self) -> None:
        assert is_in_scope(_record(role="historical")) is ScopeDecision.EXCLUDE
        assert is_in_scope(_record(role="superseded")) is ScopeDecision.EXCLUDE

    def test_non_work_kinds_are_excluded(self) -> None:
        for kind in ("reference", "audit", "decision", "template", "followup"):
            assert is_in_scope(_record(kind=kind)) is ScopeDecision.EXCLUDE

    def test_spec_kind_is_included(self) -> None:
        assert is_in_scope(_record(kind="spec")) is ScopeDecision.INCLUDE

    def test_absent_kind_means_plan(self) -> None:
        record = _record()
        assert "kind" not in record
        assert is_in_scope(record) is ScopeDecision.INCLUDE

    def test_feature_tracked_plan_follows_its_mapped_status(self) -> None:
        assert is_in_scope(_record(status="built")) is ScopeDecision.INCLUDE
        assert is_in_scope(_record(status="wired")) is ScopeDecision.EXCLUDE
        assert is_in_scope(_record(status="adopted")) is ScopeDecision.EXCLUDE
        assert is_in_scope(_record(status="deferred")) is ScopeDecision.INCLUDE

    def test_placeholder_status_needs_evidence(self) -> None:
        assert (
            is_in_scope(_record(status="<built|wired|adopted>"))
            is ScopeDecision.NEEDS_EVIDENCE
        )

    def test_unresolved_status_wins_over_an_excluded_role(self) -> None:
        record = _record(status="<built|wired|adopted>", role="historical")
        assert is_in_scope(record) is ScopeDecision.NEEDS_EVIDENCE

    def test_unresolved_status_wins_over_an_excluded_kind(self) -> None:
        record = _record(status="<built|wired|adopted>", kind="reference")
        assert is_in_scope(record) is ScopeDecision.NEEDS_EVIDENCE

    def test_status_alone_does_not_decide_membership(self) -> None:
        """An open status does not make a non-work document work."""
        assert (
            is_in_scope(_record(status="active", kind="decision"))
            is ScopeDecision.EXCLUDE
        )
        assert (
            is_in_scope(_record(status="active", role="historical"))
            is ScopeDecision.EXCLUDE
        )


class TestScopeOrRaise:
    """An unmapped status is a failure, not a silent omission.

    A document the index cannot read is a hole in the ranking, and a
    hole that is never named is invisible: the plan does not appear, the
    count is smaller, and nothing says a document was left out. The
    design says the unfilled placeholder "should fail until fixed".
    """

    def test_the_placeholder_raises(self) -> None:
        with pytest.raises(UnmappedStatusError):
            scope_or_raise(_record(status="<built|wired|adopted>"))

    def test_an_unknown_status_raises(self) -> None:
        with pytest.raises(UnmappedStatusError):
            scope_or_raise(_record(status="in-progress"))

    def test_an_absent_status_raises(self) -> None:
        record = _record()
        del record["status"]
        with pytest.raises(UnmappedStatusError):
            scope_or_raise(record)

    def test_the_error_names_the_document(self) -> None:
        with pytest.raises(UnmappedStatusError) as caught:
            scope_or_raise(_record(status="<built|wired|adopted>"))
        assert caught.value.path == "docs/plans/x.md"
        assert "docs/plans/x.md" in str(caught.value)

    def test_the_error_carries_the_status(self) -> None:
        with pytest.raises(UnmappedStatusError) as caught:
            scope_or_raise(_record(status="<built|wired|adopted>"))
        assert caught.value.status == "<built|wired|adopted>"

    def test_an_open_plan_is_returned(self) -> None:
        assert scope_or_raise(_record(status="active")) is ScopeDecision.INCLUDE

    def test_a_finished_plan_is_returned(self) -> None:
        """EXCLUDE is a decision, not a failure."""
        assert scope_or_raise(_record(status="shipped")) is ScopeDecision.EXCLUDE

    def test_a_non_work_document_is_returned(self) -> None:
        assert (
            scope_or_raise(_record(status="active", kind="decision"))
            is ScopeDecision.EXCLUDE
        )


class TestTheDeclaredCorpus:
    """The corpus is declared once, and the declaration drives the walk.

    The scope statement and the walk used to be two separate things:
    the walk's directories were hard-coded in the corpus feed and the
    statement was a module constant. A reader could not tell which
    corpus the document covered, and the two could drift.
    """

    def test_the_declared_corpus_names_the_three_live_stores(self) -> None:
        from mahavishnu.plan_execution_index.scope import (
            CORPUS_DIR_NAMES,
            corpus_directory_labels,
        )

        assert CORPUS_DIR_NAMES == ("plans", "specs", "feature-tracking")
        assert corpus_directory_labels() == (
            "docs/plans/",
            "docs/specs/",
            "docs/feature-tracking/",
        )

    def test_the_disclosure_spelling_is_derived_from_the_declaration(self) -> None:
        """One declaration, two spellings -- never two declarations."""
        from mahavishnu.plan_execution_index.scope import (
            CORPUS_DIR_NAMES,
            corpus_directory_labels,
        )

        assert corpus_directory_labels() == tuple(
            f"docs/{name}/" for name in CORPUS_DIR_NAMES
        )
        # A different corpus yields a different disclosure, from the
        # same function.
        assert corpus_directory_labels(("plans",)) == ("docs/plans/",)


class TestTheTemplateIsExcludedByKind:
    """A template is not work, and it says so with a key that reads first.

    The scope check order is status, then role, then kind. A template
    whose status nobody can map returns ``NEEDS_EVIDENCE`` at the first
    check and never reaches the kind check -- so the status has to
    resolve *and* the kind has to say "template" before the document is
    excluded as the scaffolding it is.
    """

    def test_a_template_with_a_resolvable_status_is_excluded_by_kind(self) -> None:
        from mahavishnu.plan_execution_index.scope import ScopeReason

        outcome = scope_outcome(
            {"status": "active", "role": "canonical", "kind": "template"}
        )
        assert outcome.decision is ScopeDecision.EXCLUDE
        assert outcome.reason is ScopeReason.KIND_OUT_OF_SCOPE

    def test_a_template_with_an_unresolvable_status_needs_evidence(self) -> None:
        """The status is read first, so a placeholder beats the kind."""
        from mahavishnu.plan_execution_index.scope import ScopeReason

        outcome = scope_outcome(
            {
                "status": "<built|wired|adopted>",
                "role": "canonical",
                "kind": "template",
            }
        )
        assert outcome.decision is ScopeDecision.NEEDS_EVIDENCE
        assert outcome.reason is ScopeReason.UNRESOLVED_STATUS
