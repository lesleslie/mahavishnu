"""Evaluator factories for the eval framework (REQ-EVAL-002).

The fleet's hand-rolled scorers are replaced by pydantic-evals evaluators:

* ``mahavishnu.exact_match`` → upstream :class:`EqualsExpected`;
* ``mahavishnu.contains`` → upstream :class:`Contains`, applied per case to
  the case's ``expected_output`` (the fleet's golden set grades a phrase,
  not a fixed value, so the expected phrase is read from the context and
  handed to ``Contains``);
* ``mahavishnu.llm_judge`` → upstream :class:`LLMJudge`, the first
  judge-backed evaluator. It is **not published** in :data:`EVALUATOR_NAMES`:
  no eval setting supplies a judge model, so a name-built judge would resolve
  against no provider and its spend would sit outside ``cost_budget_per_run``.
  It builds only when a caller passes an explicit ``model``.

Discovery through ``oneiric`` entry points is gone: evaluators are built
directly from a name through :func:`build_evaluator`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic_evals.evaluators import (
    Contains,
    EqualsExpected,
    EvaluationReason,
    Evaluator,
    EvaluatorContext,
    LLMJudge,
)

from mahavishnu.core.errors import EvalScoringError

# req: REQ-EVAL-002

EXACT_MATCH_NAME = "mahavishnu.exact_match"
CONTAINS_NAME = "mahavishnu.contains"
LLM_JUDGE_NAME = "mahavishnu.llm_judge"

#: The scorer names the fleet publishes, in stable order.
#: ``mahavishnu.llm_judge`` is deliberately absent until an eval setting
#: supplies a judge model and the budget guard prices its spend.
EVALUATOR_NAMES: tuple[str, ...] = (
    EXACT_MATCH_NAME,
    CONTAINS_NAME,
)

#: The default rubric for the judge-backed evaluator. Callers may override
#: it via ``build_evaluator(LLM_JUDGE_NAME, rubric=...)``.
DEFAULT_JUDGE_RUBRIC = (
    "Does the output answer the input correctly and completely relative to "
    "the expected output? Return pass=true only when the output conveys the "
    "expected answer faithfully."
)


@dataclass(repr=False)
class ContainsExpected(Evaluator[object, object, object]):
    """Scores whether the output contains the case's expected phrase.

    Upstream :class:`Contains` takes a fixed ``value``; the fleet's golden set
    carries a different expected phrase per case. This evaluator reads the
    phrase from ``ctx.expected_output`` and delegates the containment check
    to upstream ``Contains``.
    """

    case_sensitive: bool = False
    evaluation_name: str | None = None

    def evaluate(
        self, ctx: EvaluatorContext[object, object, object]
    ) -> EvaluationReason | dict[str, Any]:
        """Return whether ``ctx.output`` contains ``ctx.expected_output``."""
        if ctx.expected_output is None:
            return {}
        if ctx.expected_output == "":
            # An empty expectation would match everything, which is a
            # silently-passing case rather than a score.
            return EvaluationReason(
                value=False,
                reason="expected phrase is empty; nothing to match",
            )
        outcome = Contains(
            value=ctx.expected_output, case_sensitive=self.case_sensitive
        ).evaluate(ctx)
        reason = outcome.reason if isinstance(outcome, EvaluationReason) else None
        matched = bool(getattr(outcome, "value", outcome))
        if not matched and reason is None:
            # A failing case must say what was missing. Upstream versions
            # have returned a bare bool for failures; keep a reason either
            # way so the report's per-case reasoning is never blank.
            reason = (
                f"Output {ctx.output!r} does not contain expected phrase "
                f"{ctx.expected_output!r}"
            )
        return EvaluationReason(value=matched, reason=reason)

    def get_default_evaluation_name(self) -> str:
        """Return the published fleet name for the contains evaluator."""
        return self.evaluation_name or CONTAINS_NAME


def available_evaluators() -> list[str]:
    """Return the evaluator names :func:`build_evaluator` accepts."""
    return list(EVALUATOR_NAMES)


def build_evaluator(
    name: str,
    *,
    case_sensitive: bool | None = None,
    rubric: str | None = None,
    model: Any = None,
) -> Evaluator[Any, Any, Any]:
    """Build one evaluator from its published name.

    Args:
        name: The evaluator name, e.g. ``mahavishnu.exact_match``.
        case_sensitive: Override the contains case-sensitivity (default: the
            fleet's case-insensitive behaviour).
        rubric: Override the LLM judge's rubric.
        model: The LLM judge's model (a pydantic-ai ``Model`` or model
            name). Required for ``mahavishnu.llm_judge``, which is not
            published until an eval setting supplies a judge model.

    Returns:
        The configured evaluator.

    Raises:
        EvalScoringError: If the name is not published.
    """
    if name == EXACT_MATCH_NAME:
        return EqualsExpected(evaluation_name=EXACT_MATCH_NAME)
    if name == CONTAINS_NAME:
        return ContainsExpected(
            case_sensitive=False if case_sensitive is None else case_sensitive,
            evaluation_name=CONTAINS_NAME,
        )
    if name == LLM_JUDGE_NAME:
        if model is None:
            raise EvalScoringError(
                f"scorer {LLM_JUDGE_NAME!r} is not available: no eval setting "
                "supplies a judge model, so the judge would resolve against no "
                "provider and its spend would run outside cost_budget_per_run",
                details={"name": name, "available": list(EVALUATOR_NAMES)},
            )
        return LLMJudge(
            rubric=rubric or DEFAULT_JUDGE_RUBRIC,
            model=model,
            include_input=True,
            include_expected_output=True,
            assertion={
                "evaluation_name": LLM_JUDGE_NAME,
                "include_reason": True,
            },
        )
    available = ", ".join(EVALUATOR_NAMES)
    raise EvalScoringError(
        f"unknown scorer {name!r}; available: {available}",
        details={"name": name, "available": list(EVALUATOR_NAMES)},
    )


def build_evaluators(names: list[str]) -> list[Evaluator[Any, Any, Any]]:
    """Build every named evaluator.

    Args:
        names: The evaluator names.

    Returns:
        The configured evaluators.

    Raises:
        EvalScoringError: If any name is not published.
    """
    return [build_evaluator(name) for name in names]


__all__ = [
    "CONTAINS_NAME",
    "DEFAULT_JUDGE_RUBRIC",
    "EVALUATOR_NAMES",
    "EXACT_MATCH_NAME",
    "LLM_JUDGE_NAME",
    "ContainsExpected",
    "available_evaluators",
    "build_evaluator",
    "build_evaluators",
]
