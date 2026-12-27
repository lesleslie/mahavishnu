"""Guards on the preserved complexity-analyzer fallback table.

The fleet's complexity classifier is a **decision model** -- ``jev-latest``
over ``typesafe`` -- with a keyword phrase table as its fallback. Until
2026-12-26 the only copy of that table lived in
``config/bifrost/config.template.json``, which Plan #9 Task 9 deletes in
Phase 2, *before* Task 13 writes the replacement in Phase 3. This fixture is
the copy that survives the gap:

    docs/fixtures/llm-routing-corpus/complexity-analyzer-config.json

It holds the ``governance.complexity_analyzer_config`` block verbatim --
``classifier``, ``decision``, ``keywords`` and ``session``. The counts below
are what make an accidental edit detectable: 64 complex, 66 medium and 68
simple phrases, 198 in total, matched as text.

Plan: ``docs/plans/2026-11-28-native-llm-routing-service-implementation.md``
(Task 9's preservation step, consumed by Task 13).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

pytestmark = pytest.mark.unit

FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "fixtures"
    / "llm-routing-corpus"
    / "complexity-analyzer-config.json"
)

#: The tier sizes the table shipped with. These are the fallback's shape, not
#: a tuning target: Task 13 ports the table, and a change in size is a change
#: in behaviour that has to be made deliberately.
TIER_SIZES: dict[str, int] = {
    "complex_keywords": 64,
    "medium_keywords": 66,
    "simple_keywords": 68,
}

#: Every phrase across the three tiers.
TOTAL_KEYWORDS = 198


@pytest.fixture(scope="module")
def analyzer_config() -> dict[str, Any]:
    """The preserved ``governance.complexity_analyzer_config`` block."""
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_the_fixture_holds_the_whole_analyzer_block(
    analyzer_config: dict[str, Any],
) -> None:
    """Nothing of the block was dropped on the way into the fixture."""
    assert set(analyzer_config) == {"classifier", "decision", "keywords", "session"}


def test_the_classifier_is_a_decision_model(
    analyzer_config: dict[str, Any],
) -> None:
    """The fleet already ran a decision model, with the keywords behind it.

    ``jev-latest`` over ``typesafe`` is the shape Task 13 ports; it is not new
    work to design.
    """
    assert analyzer_config["classifier"] == "decision"
    decision = analyzer_config["decision"]
    assert decision["model"] == "jev-latest"
    assert decision["provider"] == "typesafe"


@pytest.mark.parametrize(("tier", "expected"), sorted(TIER_SIZES.items()))
def test_each_tier_keeps_its_size(
    analyzer_config: dict[str, Any], tier: str, expected: int
) -> None:
    """Each tier holds exactly the phrases it held in the config template."""
    assert len(analyzer_config["keywords"][tier]) == expected


def test_the_fallback_table_is_198_keywords(
    analyzer_config: dict[str, Any],
) -> None:
    """The three tiers together are the 198-keyword fallback table."""
    keywords = analyzer_config["keywords"]
    assert sum(len(entries) for entries in keywords.values()) == TOTAL_KEYWORDS


def test_every_keyword_is_a_non_empty_phrase(
    analyzer_config: dict[str, Any],
) -> None:
    """A truncated or emptied entry would silently shrink the fallback."""
    for entries in analyzer_config["keywords"].values():
        for phrase in entries:
            assert isinstance(phrase, str)
            assert phrase.strip(), "an empty keyword phrase is in the table"
