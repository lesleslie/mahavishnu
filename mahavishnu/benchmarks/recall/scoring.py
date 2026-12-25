"""Recall scoring for the benchmark runner (REQ-FLEETMEM-001)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

# req: REQ-FLEETMEM-001

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence


def rank_of_first_match(
    expected_ids: Sequence[str], returned_ids: Sequence[str]
) -> int | None:
    """Return the 1-based rank of the first expected id, or ``None``.

    The first expected id is the most-preferred label; the rank reported
    is the best (lowest) position any expected id holds in the returned
    list. ``None`` means the surface did not return any expected id.
    """
    positions: dict[str, int] = {}
    for index, returned_id in enumerate(returned_ids, 1):
        positions.setdefault(returned_id, index)
    ranks = [positions[expected] for expected in expected_ids if expected in positions]
    return min(ranks) if ranks else None


def recall_at_k(records: Iterable[Mapping[str, Any]], k: int) -> float:
    """Return the fraction of records whose expected id ranked within ``k``.

    Raises:
        ValueError: If ``k`` is less than 1 or ``records`` is empty — an
            empty result set must fail the floor, never score as zero.
    """
    if k < 1:
        raise ValueError(f"k must be >= 1, got {k}")
    rows = list(records)
    if not rows:
        raise ValueError("cannot compute recall over zero records")
    hits = sum(
        1
        for row in rows
        if (rank := row.get("expected_rank")) is not None and rank <= k
    )
    return hits / len(rows)
