"""The corpus feed must mint repo-scoped plan ids.

``discover_records`` used to mint ``plan-<repo-relative path>`` — a slug
that is not repo-scoped, is not a legal ``PlanIndexStore`` key
(``_validate_plan_id`` requires 32 lowercase hex chars), and is skipped by
``store.list_all()`` because its key contains a "/". Every record the
rebuild cycle wrote was therefore invisible to ``store.get()``, to
``store.list_all()``, and to ``mahavishnu_plan_list`` — and two repos
holding the same relative path minted the same id, which is the collision
the repo-scoped derivation exists to prevent.
"""

from __future__ import annotations

from pathlib import Path
import re

from mahavishnu.plan_index.cron_core import discover_records
from mahavishnu.plan_index.rebuild import PlanIndexRebuilder
from mahavishnu.plan_index.store import VALID_PLAN_ID, PlanIndexStore
from mahavishnu.plan_index.testing import FakeMCP

REPO_ROOT = Path(__file__).resolve().parents[3]


def _records() -> list:
    return discover_records(REPO_ROOT)


def test_the_corpus_is_not_empty() -> None:
    """Guard: every other assertion would pass vacuously on an empty corpus."""
    assert _records()


def test_discovered_plan_id_is_32_hex_chars() -> None:
    for record in _records():
        assert re.fullmatch(VALID_PLAN_ID, record.plan_id), record.path


def test_the_record_plan_id_matches_the_rebuilder_derivation() -> None:
    """One derivation, shared by the corpus feed and the store."""
    rebuilder = PlanIndexRebuilder()
    for record in _records():
        assert record.plan_id == rebuilder.derive_plan_id(record.repo, record.path)


def test_two_repos_with_the_same_relative_path_get_different_plan_ids() -> None:
    """The cross-repo collision the repo-scoped derivation prevents."""
    rebuilder = PlanIndexRebuilder()
    akosha = rebuilder.derive_plan_id(
        "https://github.com/lesleslie/akosha", "docs/plans/x.md"
    )
    mahavishnu = rebuilder.derive_plan_id(
        "https://github.com/lesleslie/mahavishnu", "docs/plans/x.md"
    )
    assert akosha != mahavishnu


def test_the_same_plan_gets_the_same_id_across_runs() -> None:
    first = {r.path: r.plan_id for r in _records()}
    second = {r.path: r.plan_id for r in _records()}
    assert first == second


async def test_a_discovered_record_is_readable_from_the_store() -> None:
    """The repair, end to end: the store can read what the feed writes."""
    store = PlanIndexStore(FakeMCP())
    record = _records()[0]
    await store.upsert(record)
    assert await store.get(record.plan_id) is not None
    assert any(r.get("plan_id") == record.plan_id for r in await store.list_all())
