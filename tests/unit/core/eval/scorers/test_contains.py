"""Contract tests for the contains evaluator (REQ-EVAL-002).

The contains evaluator is what makes the dogfood golden set gradeable: the
expected value for "which pool selector minimizes latency?" is a phrase
(``least_loaded``), not the whole answer. It delegates the containment check
to upstream pydantic-evals ``Contains`` applied to the case's expected
output.
"""

from __future__ import annotations

from pydantic_evals import Case, Dataset
import pytest

from mahavishnu.core.eval.evaluators import CONTAINS_NAME, build_evaluator

# req: REQ-EVAL-002


def _result(actual: str, expected: str, *, case_sensitive: bool | None = None):
    """Run the contains evaluator over one case and return its verdict."""
    evaluator = (
        build_evaluator(CONTAINS_NAME)
        if case_sensitive is None
        else build_evaluator(CONTAINS_NAME, case_sensitive=case_sensitive)
    )
    dataset = Dataset(
        name="contains",
        cases=[Case(name="c1", inputs="q", expected_output=expected)],
        evaluators=[evaluator],
    )
    report = dataset.evaluate_sync(lambda _inputs: actual)
    return report.cases[0].assertions[CONTAINS_NAME]


@pytest.mark.req(["REQ-EVAL-002"])
def test_a_contained_phrase_passes() -> None:
    """An output that contains the phrase passes."""
    result = _result("Use least_loaded because the pool is saturated.", "least_loaded")
    assert result.value is True


@pytest.mark.req(["REQ-EVAL-002"])
def test_a_missing_phrase_fails_with_a_reason() -> None:
    """An output that does not contain the phrase fails, with a reason."""
    result = _result("Use round_robin.", "least_loaded")
    assert result.value is False
    assert result.reason is not None
    assert "least_loaded" in result.reason


@pytest.mark.req(["REQ-EVAL-002"])
def test_matching_is_case_insensitive_by_default() -> None:
    """A differently-cased phrase still matches by default."""
    assert _result("Use LEAST_LOADED here.", "least_loaded").value is True


@pytest.mark.req(["REQ-EVAL-002"])
def test_case_sensitivity_can_be_required() -> None:
    """A case-sensitive evaluator rejects a differently-cased phrase."""
    assert (
        _result("Use LEAST_LOADED here.", "least_loaded", case_sensitive=True).value
        is False
    )
    assert (
        _result("Use least_loaded here.", "least_loaded", case_sensitive=True).value
        is True
    )


@pytest.mark.req(["REQ-EVAL-002"])
def test_an_empty_expectation_fails() -> None:
    """An empty expectation matches nothing rather than everything."""
    result = _result("anything", "")
    assert result.value is False
    assert result.reason is not None
