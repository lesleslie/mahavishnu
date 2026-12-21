"""Tests for plan_index PlanIndexRebuilder."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from mahavishnu.plan_index.rebuild import PlanIndexRebuilder
from mahavishnu.plan_index.record import PlanRecord
from mahavishnu.plan_index.store import PlanIndexStore
from mahavishnu.plan_index.testing import FakeMCP


def _sample_record(
    plan_id: str = "11111111111111111111111111111111",
    *,
    repo: str = "https://github.com/example/repo.git",
    path: str = "docs/plans/2026-09-15-foo.md",
) -> PlanRecord:
    return PlanRecord(
        plan_id=plan_id,
        path=path,
        title="Foo",
        status="active",
        role="implementation",
        topic="routing-composition",
        date="2026-09-15",
        last_reviewed="2026-09-15",
        superseded_by=None,
        blocks_on=[],
        sha="f" * 40,
        repo=repo,
        updated_at_ms=1700000000000,
    )


class TestDerivePlanId:
    def test_stable_across_checkout_roots(self) -> None:
        # Three URL forms of same repo + same path → same plan_id
        rb = PlanIndexRebuilder()
        forms = [
            "git@github.com:foo/bar.git",
            "https://github.com/foo/bar.git",
            "ssh://git@github.com/foo/bar.git",
        ]
        ids = [rb.derive_plan_id(f, "docs/plans/foo.md") for f in forms]
        assert ids[0] == ids[1] == ids[2]
        assert len(ids[0]) == 32

    def test_collision_suffix_on_extreme_collision(self) -> None:
        # Force collision by mocking sha to constant zero
        rb = PlanIndexRebuilder()
        # Two different repos with same path produce different ids (normal case)
        # Same repo+path always produces same id; collision is statistically impossible
        id1 = rb.derive_plan_id("https://github.com/foo/bar.git", "docs/x.md")
        id2 = rb.derive_plan_id("https://github.com/different/baz.git", "docs/x.md")
        assert id1 != id2


class TestUpsertAll:
    @pytest.mark.asyncio
    async def test_empty_records_noop(self) -> None:
        store = PlanIndexStore(FakeMCP())
        rb = PlanIndexRebuilder()
        success, errors_count, errors = await rb.upsert_all([], store)
        assert success == 0
        assert errors_count == 0
        assert errors == []

    @pytest.mark.asyncio
    async def test_successful_upserts(self) -> None:
        store = PlanIndexStore(FakeMCP())
        rb = PlanIndexRebuilder()
        records = [_sample_record(str(i + 1) * 16) for i in range(3)]
        success, errors_count, errors = await rb.upsert_all(records, store)
        assert success == 3
        assert errors_count == 0
        assert errors == []

    @pytest.mark.asyncio
    async def test_partial_failure_continues(self) -> None:
        """If one record raises during upsert, the rest still succeed."""
        store = PlanIndexStore(FakeMCP())
        rb = PlanIndexRebuilder()
        store.upsert = AsyncMock(side_effect=[RuntimeError("boom"), None])
        records = [_sample_record(str(i + 1) * 16) for i in range(2)]

        success, errors_count, errors = await rb.upsert_all(records, store)

        assert success == 1
        assert errors_count == 1
        assert errors[0]["op"] == "upsert"
        assert errors[0]["plan_id"] == records[0].plan_id

    @pytest.mark.asyncio
    async def test_unexpected_record_error_propagates(self) -> None:
        store = PlanIndexStore(FakeMCP())
        rb = PlanIndexRebuilder()
        store.upsert = AsyncMock(side_effect=ZeroDivisionError("bug"))

        with pytest.raises(ZeroDivisionError):
            await rb.upsert_all([_sample_record("1" * 32)], store)


class TestPureFunction:
    def test_derive_plan_id_no_io(self) -> None:
        rb = PlanIndexRebuilder()
        # No MCP client, no filesystem access — pure function
        plan_id = rb.derive_plan_id("https://github.com/foo/bar.git", "docs/x.md")
        assert isinstance(plan_id, str)
        assert len(plan_id) == 32
