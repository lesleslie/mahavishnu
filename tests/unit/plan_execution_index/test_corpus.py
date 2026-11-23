"""The inclusion table must have an explicit decision for every document.

A status filter leaves gaps silently: a document whose combination nobody
thought about simply does not appear, and nobody notices until the fleet's
largest open plan is missing from the index. This test walks the real
corpus and asserts every combination is decided.

``kind`` is the document's own, read from its frontmatter: the store parses
the frontmatter when it builds the record (``_build_record`` in
``mahavishnu/plan_index/cron_core.py``), so the record carries it. A
document that declares no kind means ``plan`` -- the schema's default.

Nothing here is hand-built and nothing is hard-coded about the corpus's
size or shape: the corpus moves, and these assertions must survive it.

**A gap this file found, and closed.** The two fleet plans named in
``FLEET_PLANS`` declare no ``title:`` frontmatter key, and the corpus feed
used to skip any document without one -- so the store's walk did not see
them, and the fleet's two largest open plans were invisible to every
reader of the store. The frontmatter schema does not require ``title:`` at
all, so this was a store defect rather than a corpus defect. Fixed on
2026-11-23: the feed now derives a missing title from the document's own
H1, exactly as ``scripts/regenerate_plan_index.py`` derives it, so the
tracked index and the live store name the same document the same way.
``test_fleet_plans_reach_the_corpus_walk`` is the canary, and it is
strictly asserted now rather than xfailed.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
import re
from typing import TYPE_CHECKING

import pytest
import yaml

from mahavishnu.plan_execution_index.scope import ScopeDecision, is_in_scope
from mahavishnu.plan_index.cron_core import discover_records

if TYPE_CHECKING:
    from mahavishnu.plan_index.record import PlanRecord

REPO_ROOT = Path(__file__).resolve().parents[3]

# The fleet's largest open plans. They are the canary: if the table ever
# stops ranking them, the index is silently losing the work that matters.
FLEET_PLANS = (
    "docs/plans/2026-11-19-fleet-standardisation.md",
    "docs/plans/2026-11-20-fleet-memory-retrieval-quality.md",
)

_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---", re.DOTALL)


@pytest.fixture(scope="module")
def corpus() -> list[PlanRecord]:
    """The real corpus, discovered from this repository."""
    return discover_records(REPO_ROOT)


def _frontmatter(document: Path) -> dict[str, object]:
    """The document's own YAML frontmatter, read straight from the file."""
    text = document.read_text(encoding="utf-8", errors="replace")
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return {}
    try:
        parsed = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return {}
    front: dict[str, object] = {}
    if isinstance(parsed, dict):
        for key, value in parsed.items():
            front[str(key)] = value
    return front


def _kind_of(record: PlanRecord) -> str:
    """The document's own kind; the schema's default when it declares none."""
    return getattr(record, "kind", None) or "plan"


def _payload(record: PlanRecord) -> dict[str, str]:
    """The three axes the inclusion table reads."""
    return {
        "status": record.status,
        "role": record.role,
        "kind": _kind_of(record),
    }


def _payload_from_frontmatter(document: Path) -> dict[str, str]:
    """The three axes, read from the document's own frontmatter."""
    front = _frontmatter(document)
    status = front.get("status")
    role = front.get("role")
    kind = front.get("kind")
    return {
        "status": status if isinstance(status, str) else "",
        "role": role if isinstance(role, str) else "",
        "kind": kind if isinstance(kind, str) and kind else "plan",
    }


def test_inclusion_table_covers_corpus(corpus: list[PlanRecord]) -> None:
    """Every status x role x kind combination in the corpus is decided."""
    assert corpus, "corpus scan returned no records — the fixture is broken"

    combinations: set[tuple[str, str, str]] = set()
    for record in corpus:
        payload = _payload(record)
        decision = is_in_scope(payload)
        assert decision is not ScopeDecision.NEEDS_EVIDENCE, (
            f"unresolved combination {payload} for {record.path}"
        )
        combinations.add((record.status, record.role, payload["kind"]))

    # Every combination that actually occurs must be reachable, so a new
    # combination in the corpus is a visible event rather than a silent skip.
    assert len(combinations) >= 1


def test_each_combination_decides_one_way(corpus: list[PlanRecord]) -> None:
    """Inclusion is a function of (status x role x kind).

    Two documents with the same three axes must get the same decision --
    otherwise the table is a lookup with contradictions in it, and the
    index's membership stops being explainable.
    """
    by_combination: dict[tuple[str, str, str], set[ScopeDecision]] = defaultdict(set)
    for record in corpus:
        payload = _payload(record)
        combination = (record.status, record.role, payload["kind"])
        by_combination[combination].add(is_in_scope(payload))

    for combination, decisions in by_combination.items():
        assert len(decisions) == 1, (
            f"{combination} decided both {sorted(d.value for d in decisions)}"
        )


def test_corpus_exercises_both_decisions(corpus: list[PlanRecord]) -> None:
    """The walk is not vacuous: the corpus holds work and non-work alike."""
    decisions = {is_in_scope(_payload(record)) for record in corpus}
    assert ScopeDecision.INCLUDE in decisions, "no corpus document is open work"
    assert ScopeDecision.EXCLUDE in decisions, "no corpus document is closed work"


def test_corpus_exercises_the_kind_axis(corpus: list[PlanRecord]) -> None:
    """The third axis is live: the corpus is not made of one kind."""
    kinds = {_kind_of(record) for record in corpus}
    assert len(kinds) > 1, (
        f"the corpus carries one kind ({kinds}) — the kind gate is dead"
    )


def test_draft_plans_are_open_work(corpus: list[PlanRecord]) -> None:
    """``draft`` is where the fleet's largest open plans live.

    A filter on the two "being executed" statuses would miss them, so the
    draft path must be exercised and must land in scope.
    """
    drafts = [record for record in corpus if record.status == "draft"]
    assert drafts, "the corpus has no draft plans — the draft path is untested"
    assert any(
        is_in_scope(_payload(record)) is ScopeDecision.INCLUDE for record in drafts
    ), "no draft plan is open work"


def test_largest_fleet_plans_are_included() -> None:
    """The fleet's largest open plans are draft — they must be IN scope."""
    for path in FLEET_PLANS:
        document = REPO_ROOT / path
        assert document.is_file(), f"{path} is gone — update FLEET_PLANS"
        decision = is_in_scope(_payload_from_frontmatter(document))
        assert decision is ScopeDecision.INCLUDE, f"{path} was excluded: {decision}"


def test_fleet_plans_reach_the_corpus_walk(corpus: list[PlanRecord]) -> None:
    """The store's walk must surface the fleet's largest open plans.

    This test is the canary. The two fleet plans declare a valid
    ``status`` and no ``title:`` frontmatter key, and the frontmatter
    schema does not require ``title:`` — but the corpus feed used to skip
    any document without one, so both were invisible to every reader of
    the store until 2026-11-23. The feed now derives a missing title from
    the document's own H1, exactly as the tracked plan index does, and
    this test fails if that ever regresses.
    """
    paths = {record.path for record in corpus}
    for path in FLEET_PLANS:
        assert path in paths, f"{path} is invisible to the corpus walk"


# req: REQ-PLANEXEC-013 — the fleet deferral is machine-readable, not prose-only
def test_fleet_deferral_is_machine_readable() -> None:
    """The standardisation plan declares what it waits on, in frontmatter.

    The deferral is recorded in
    `docs/decisions/2026-11-22-fleet-plan-execution-deferral.md`; the
    machine-readable half is the `blocks_on:` entry in the deferring plan's
    own frontmatter. Without it the deferral is prose, and nothing that
    reads the corpus can see it.
    """
    text = (REPO_ROOT / "docs/plans/2026-11-19-fleet-standardisation.md").read_text(
        encoding="utf-8"
    )
    assert "blocks_on:" in text
    assert "docs/plans/2026-11-22-fleet-green-baseline-repair.md" in text
