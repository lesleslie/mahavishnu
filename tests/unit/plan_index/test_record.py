"""Tests for plan_index PlanRecord dataclass."""

from __future__ import annotations

import pytest

from mahavishnu.plan_index.record import PlanRecord


def _sample(**overrides: object) -> PlanRecord:
    defaults: dict[str, object] = {
        "plan_id": "abcdef0123456789abcdef0123456789",  # 32 hex chars
        "path": "docs/plans/2026-09-15-foo.md",
        "title": "Foo",
        "status": "draft",
        "role": "implementation",
        "topic": "routing-composition",
        "date": "2026-09-15",
        "last_reviewed": "2026-09-15",
        "superseded_by": None,
        "blocks_on": [],
        "sha": "f" * 40,
        "repo": "github.com/example/repo",
        "updated_at_ms": 1700000000000,
    }
    defaults.update(overrides)
    return PlanRecord(**defaults)


class TestPlanRecordShape:
    def test_required_fields_construct(self) -> None:
        rec = _sample()
        assert rec.plan_id == "abcdef0123456789abcdef0123456789"
        assert rec.path == "docs/plans/2026-09-15-foo.md"
        assert rec.status == "draft"

    def test_frozen_prevents_mutation(self) -> None:
        rec = _sample()
        with pytest.raises((AttributeError, Exception)):  # FrozenInstanceError
            rec.title = "Bar"

    def test_kw_only_required(self) -> None:
        # Positional args are rejected at construction
        with pytest.raises(TypeError):
            PlanRecord("id", "path", "title")

    def test_status_is_a_plain_str_and_accepts_an_unseen_vocabulary(self) -> None:
        """A new status must not raise: the vocabulary belongs to the scope table."""
        record = _sample(status="in-review")
        assert record.status == "in-review"

    def test_role_is_a_plain_str_and_accepts_an_unseen_vocabulary(self) -> None:
        """A new role must not raise: the vocabulary belongs to the scope table."""
        record = _sample(role="runbook")
        assert record.role == "runbook"

    def test_an_unmapped_role_is_excluded_by_the_scope_table(self) -> None:
        """The record reports the role; the scope table is what judges it.

        The corpus feed must not raise on a role it does not know: one
        document outside the vocabulary used to take the whole scan down
        with it. The scope table excludes it instead, and says why.
        """
        from mahavishnu.plan_execution_index.scope import (
            ScopeDecision,
            ScopeReason,
            scope_outcome,
        )

        record = _sample(role="runbook", status="draft")
        outcome = scope_outcome(
            {"status": record.status, "role": record.role, "kind": record.kind}
        )

        assert outcome.decision is ScopeDecision.EXCLUDE
        assert outcome.reason is ScopeReason.ROLE_OUT_OF_SCOPE
        assert outcome.detail == "runbook"

    def test_lifecycle_state_default_is_none(self) -> None:
        rec = _sample()
        assert rec.lifecycle_state is None

    def test_lifecycle_state_accepts_feature_tracking_values(self) -> None:
        rec = _sample(lifecycle_state="adopted")
        assert rec.lifecycle_state == "adopted"


class TestPlanRecordBlocksOn:
    def test_blocks_on_accepts_plan_ids(self) -> None:
        rec = _sample(
            blocks_on=[
                "11111111111111111111111111111111",
                "22222222222222222222222222222222",
            ]
        )
        assert len(rec.blocks_on) == 2

    def test_blocks_on_empty_default(self) -> None:
        rec = _sample()
        assert rec.blocks_on == []


# req: REQ-PLANEXEC-003 — PlanRecord carries the plan's declared requirements and related plans
def test_record_carries_requirements_and_related_plans() -> None:
    """The record keeps what the plan actually declared."""
    record = _sample(
        requirements=[{"id": "REQ-X-001", "title": "Does a thing"}],
        related_plans=["docs/plans/y.md"],
    )
    assert record.requirements[0]["id"] == "REQ-X-001"
    assert record.related_plans == ["docs/plans/y.md"]


def test_requirements_and_related_plans_default_to_empty() -> None:
    """Existing construction sites keep working unchanged."""
    record = _sample()
    assert record.requirements == []
    assert record.related_plans == []


def test_kind_defaults_to_plan() -> None:
    record = _sample()
    assert record.kind == "plan"


def test_kind_is_a_plain_str_and_accepts_an_unseen_vocabulary() -> None:
    """A new kind must not raise: the vocabulary is extensible by design."""
    record = _sample(kind="audit")
    assert record.kind == "audit"


def test_requirements_default_is_not_shared_between_records() -> None:
    """The mutable default must not be shared (slots dataclass)."""
    first = _sample()
    second = _sample()
    first.requirements.append({"id": "REQ-X-001"})
    assert second.requirements == []
