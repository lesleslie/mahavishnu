"""Dataset model for the eval framework (REQ-EVAL-002).

The cases themselves are upstream :class:`pydantic_evals.Case` objects. The
fleet's :class:`Dataset` wraps them to keep one guarantee upstream's
``Dataset`` has no equivalent for: an ordered, content-addressed collection
whose ``content_hash`` is the digest of the source material, so two datasets
with the same hash are the same dataset regardless of where they were loaded
from.

See ``docs/plans/2026-11-28-pydantic-ai-adoption-surface-completion.md``
Phase F.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, model_validator
from pydantic_evals import Case
from pydantic_evals import Dataset as PydanticEvalDataset

from mahavishnu.core.errors import EvalDatasetLoadError

if TYPE_CHECKING:
    from pydantic_evals.evaluators import Evaluator, ReportEvaluator

# req: REQ-EVAL-002


class Dataset(BaseModel):
    """An immutable, content-addressed collection of evaluation cases.

    ``content_hash`` is the digest of the source material, so two datasets
    with the same hash are the same dataset regardless of where they were
    loaded from. The cases are upstream ``Case`` instances, so the same
    collection can be handed straight to ``pydantic_evals.Dataset`` via
    :meth:`to_upstream`.
    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    name: str
    cases: list[Case[str, str, dict[str, Any]]]
    content_hash: str
    version: str = "v0"

    @model_validator(mode="after")
    def _require_at_least_one_case(self) -> Dataset:
        """Reject an empty dataset — a run over zero cases proves nothing."""
        if not self.cases:
            raise ValueError("a dataset must contain at least one case")
        return self

    @model_validator(mode="after")
    def _require_unique_report_names(self) -> Dataset:
        """Reject colliding report names.

        The engine maps each upstream report case back to its dataset case
        by report name, so two cases reporting the same name would misfile
        results and budget skips. A named case reports its name; an unnamed
        one reports ``Case <1-based index>`` (upstream's convention), and
        the two forms can collide just as two named cases can.
        """
        seen: dict[str, int] = {}
        for index, case in enumerate(self.cases, start=1):
            name = case.name or f"Case {index}"
            if name in seen:
                raise ValueError(
                    f"duplicate case name {name!r} (cases {seen[name]} and "
                    f"{index}); case names must be unique"
                )
            seen[name] = index
        return self

    def to_upstream(
        self,
        *,
        evaluators: list[Evaluator[Any, Any, Any]] | None = None,
        report_evaluators: list[ReportEvaluator[Any, Any, Any]] | None = None,
    ) -> PydanticEvalDataset[str, str, dict[str, Any]]:
        """Build the ``pydantic_evals.Dataset`` that runs these cases.

        Args:
            evaluators: The evaluators to attach to the dataset.
            report_evaluators: The report-level evaluators to attach.

        Returns:
            An upstream dataset carrying this dataset's name and cases.
        """
        return PydanticEvalDataset(
            name=self.name,
            cases=list(self.cases),
            evaluators=evaluators or [],
            report_evaluators=report_evaluators or [],
        )


__all__ = [
    "Case",
    "Dataset",
    "EvalDatasetLoadError",
]
