"""Contract tests for the exact-match evaluator (REQ-EVAL-002).

``mahavishnu.exact_match`` is upstream pydantic-evals ``EqualsExpected``:
an exact match passes and a mismatch fails.
"""

from __future__ import annotations

from pydantic_evals import Case, Dataset
import pytest

from mahavishnu.core.eval.evaluators import EXACT_MATCH_NAME, build_evaluator

# req: REQ-EVAL-002


def _result(actual: str, expected: str):
    """Run the exact-match evaluator over one case and return its verdict."""
    dataset = Dataset(
        name="exact",
        cases=[Case(name="c1", inputs="q", expected_output=expected)],
        evaluators=[build_evaluator(EXACT_MATCH_NAME)],
    )
    report = dataset.evaluate_sync(lambda _inputs: actual)
    return report.cases[0].assertions[EXACT_MATCH_NAME]


@pytest.mark.req(["REQ-EVAL-002"])
def test_matching_output_passes() -> None:
    """Identical actual and expected output passes."""
    assert _result("hello", "hello").value is True


@pytest.mark.req(["REQ-EVAL-002"])
def test_mismatched_output_fails() -> None:
    """Different actual and expected output fails."""
    assert _result("hi", "hello").value is False


@pytest.mark.req(["REQ-EVAL-002"])
def test_exact_match_is_case_sensitive() -> None:
    """The default EqualsExpected comparison is exact, case included."""
    assert _result("HELLO", "hello").value is False


@pytest.mark.req(["REQ-EVAL-002"])
def test_exact_match_is_built_from_the_published_name() -> None:
    """The published name builds upstream ``EqualsExpected``."""
    from pydantic_evals.evaluators import EqualsExpected

    evaluator = build_evaluator(EXACT_MATCH_NAME)
    assert isinstance(evaluator, EqualsExpected)
    assert evaluator.evaluation_name == EXACT_MATCH_NAME
