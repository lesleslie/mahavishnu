"""Report-level evaluators for the eval framework (REQ-EVAL-002/REQ-EVAL-009).

Report-level evaluators produce the ``EvaluationReport.analyses`` entries
that :func:`mahavishnu.core.eval.report.render_run_markdown` renders in a
run's ``## Analyses`` section. They are built directly from a published
name, the same way :func:`~mahavishnu.core.eval.evaluators.build_evaluator`
builds case-level evaluators.

Nothing here is applied by default: a report-level evaluator is only
meaningful over a closed label set, so a run opts in through
``EvalSettings.report_evaluators``, ``--report-evaluators``, or the MCP
tool's ``params["report_evaluators"]``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mahavishnu.core.errors import EvalEngineError

if TYPE_CHECKING:
    from pydantic_evals.evaluators import ReportEvaluator

# req: REQ-EVAL-002, REQ-EVAL-009

CONFUSION_MATRIX_NAME = "mahavishnu.confusion_matrix"

#: The report-evaluator names the fleet publishes, in stable order.
REPORT_EVALUATOR_NAMES: tuple[str, ...] = (CONFUSION_MATRIX_NAME,)


def available_report_evaluators() -> list[str]:
    """Return the report-evaluator names :func:`build_report_evaluator` accepts."""
    return list(REPORT_EVALUATOR_NAMES)


def build_report_evaluator(name: str) -> ReportEvaluator[Any, Any, Any]:
    """Build one report-level evaluator from its published name.

    Args:
        name: The report-evaluator name, e.g. ``mahavishnu.confusion_matrix``.

    Returns:
        The configured upstream ``ReportEvaluator``.

    Raises:
        EvalEngineError: If the name is not published.
    """
    if name == CONFUSION_MATRIX_NAME:
        from pydantic_evals.evaluators import ConfusionMatrixEvaluator

        return ConfusionMatrixEvaluator()
    available = ", ".join(REPORT_EVALUATOR_NAMES)
    raise EvalEngineError(
        f"unknown report evaluator {name!r}; available: {available}",
        details={
            "kind": "report evaluator",
            "name": name,
            "available": list(REPORT_EVALUATOR_NAMES),
        },
    )


def build_report_evaluators(names: list[str]) -> list[ReportEvaluator[Any, Any, Any]]:
    """Build every named report-level evaluator.

    Args:
        names: The report-evaluator names.

    Returns:
        The configured report-level evaluators.

    Raises:
        EvalEngineError: If any name is not published.
    """
    return [build_report_evaluator(name) for name in names]


__all__ = [
    "CONFUSION_MATRIX_NAME",
    "REPORT_EVALUATOR_NAMES",
    "available_report_evaluators",
    "build_report_evaluator",
    "build_report_evaluators",
]
