"""Markdown report writer for evaluation runs (REQ-EVAL-009).

A run's durable output is the SQLite store; this module renders the
same data as a Markdown file an operator can read, diff, and paste into
a review. Report-level analyses (the golden set's confusion matrix, for
example) come from pydantic-evals' ``EvaluationReport.analyses`` and are
rendered in an ``## Analyses`` section when the engine supplies them.

**No template engine.** The report is a table of sections built from
lists of lines. Jinja2 is not a dependency of this project, and adding
one to render four sections would be a worse trade than the twenty
lines it replaces.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from mahavishnu.core.errors import EvalStorageError

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from pydantic_evals.reporting import EvaluationReport

    from mahavishnu.core.eval.storage import CaseRecord, RunRecord, ScoreRecord

# req: REQ-EVAL-009


def _fmt_time(value: datetime | None) -> str:
    """Format a timestamp for the report.

    Args:
        value: The timestamp, or ``None``.

    Returns:
        An ISO-8601 string, or ``"-"`` when there is no timestamp.
    """
    return value.isoformat() if value is not None else "-"


def _fmt_optional(value: str | None) -> str:
    """Format an optional string for the report.

    Args:
        value: The string, or ``None``.

    Returns:
        The string, or ``"-"`` when it is absent.
    """
    return value if value else "-"


def _fmt_score(value: float | None) -> str:
    """Format an optional aggregate score for the report.

    Args:
        value: The score, or ``None`` when no case was scored.

    Returns:
        The score to three decimals, or ``"-"`` when there is none.
    """
    return "-" if value is None else f"{value:.3f}"


def _report_filename(run_id: str) -> str:
    """Validate a run id for use as a report filename.

    The run id becomes the file's stem, so a value carrying a path
    separator, a traversal component, or a null byte is refused.

    Args:
        run_id: The run's id.

    Returns:
        The validated run id.

    Raises:
        EvalStorageError: If the run id is not a safe filename component.
    """
    raw = str(run_id)
    if not raw.strip():
        raise EvalStorageError("the run id is empty", details={"run_id": raw})
    if "\x00" in raw:
        raise EvalStorageError(
            "the run id contains a null byte", details={"run_id": raw}
        )
    if "/" in raw or "\\" in raw or raw in {".", ".."}:
        raise EvalStorageError(
            f"the run id {raw!r} is not a safe report filename",
            details={"run_id": raw},
        )
    return raw


def _score_lines(
    case: CaseRecord,
    scores: Sequence[ScoreRecord],
) -> list[str]:
    """Render one case's scores as report lines.

    Args:
        case: The case result the scores belong to.
        scores: The scores, in the order they were produced.

    Returns:
        The report lines for the case's score block.
    """
    if not scores:
        return ["  - _no scores recorded_"]
    lines: list[str] = []
    for score in scores:
        reasoning = f" — {score.reasoning}" if score.reasoning else ""
        lines.append(f"  - `{score.scorer_name}` **{score.value:.3f}**{reasoning}")
    return lines


def _case_lines(
    case: CaseRecord,
    scores_by_case: dict[str, list[ScoreRecord]],
) -> list[str]:
    """Render one case result as report lines.

    Args:
        case: The case result.
        scores_by_case: The scores, keyed by ``CaseRecord.id``.

    Returns:
        The report lines for the case.
    """
    lines = [
        f"### Case {case.case_index + 1} — `{case.case_id}`",
        "",
        f"- **Result id**: `{case.id}`",
        f"- **Scored**: {'yes' if case.scored else 'no'}",
    ]
    if case.error is not None:
        lines.append(f"- **Error**: `{case.error}`")
    lines.append("")
    lines.append("**Output**")
    lines.append("")
    lines.append("```text")
    lines.append(case.actual if case.actual else "(empty output)")
    lines.append("```")
    lines.append("")
    lines.append("**Scores**")
    lines.append("")
    lines.extend(_score_lines(case, scores_by_case.get(case.id, [])))
    lines.append("")
    return lines


def _analysis_lines(analysis: Any) -> list[str]:
    """Render one pydantic-evals ``ReportAnalysis`` as Markdown lines.

    Args:
        analysis: A ``ConfusionMatrix``, ``ScalarResult`` or similar object
            from ``EvaluationReport.analyses``.

    Returns:
        The report lines for the analysis.
    """
    title = str(getattr(analysis, "title", "Analysis"))
    lines = [f"### {title}", ""]
    if getattr(analysis, "type", None) == "confusion_matrix":
        labels = [str(label) for label in analysis.class_labels]
        lines.append("| Expected \\ Predicted | " + " | ".join(labels) + " |")
        lines.append("| --- |" + " --- |" * len(labels))
        for index, label in enumerate(labels):
            row = analysis.matrix[index]
            cells = " | ".join(str(int(value)) for value in row)
            lines.append(f"| {label} | {cells} |")
        lines.append("")
        return lines
    if hasattr(analysis, "value"):
        unit = getattr(analysis, "unit", None)
        suffix = f" {unit}" if unit else ""
        lines.extend([f"- **{title}**: {analysis.value}{suffix}", ""])
        return lines
    lines.extend([f"- {analysis}", ""])
    return lines


def default_report_path(db_path: str | Path, run_id: str) -> Path:
    """Return the default path for a run's Markdown report.

    The report lives beside the run store, in a ``reports`` directory:
    ``<store dir>/reports/{run_id}.md``. Deriving it from the store's
    location keeps the two from drifting apart -- an operator who
    points ``db_path`` somewhere else gets their reports there too,
    not in the default location as well.

    Args:
        db_path: The run store's path.
        run_id: The run's id.

    Returns:
        The path the report belongs at.

    Raises:
        EvalStorageError: If the run id is not a safe filename component.
    """
    reports_dir = Path(db_path).expanduser().parent / "reports"
    candidate = reports_dir / f"{_report_filename(run_id)}.md"
    try:
        candidate.resolve().relative_to(reports_dir.resolve())
    except ValueError as exc:
        raise EvalStorageError(
            f"the report path {candidate} escapes {reports_dir}",
            details={"path": str(candidate), "root": str(reports_dir)},
        ) from exc
    return candidate


def render_run_markdown(
    run: RunRecord,
    cases: Sequence[CaseRecord],
    scores: Sequence[ScoreRecord],
    *,
    evaluation_report: EvaluationReport[Any, Any, Any] | None = None,
) -> str:
    """Render a run as Markdown.

    Args:
        run: The run record.
        cases: The run's case results.
        scores: The run's scores.
        evaluation_report: The engine's pydantic-evals report, whose
            ``analyses`` (the confusion matrix, for example) are rendered
            in an ``## Analyses`` section.

    Returns:
        The Markdown document.
    """
    summary = run.summary
    model_names = ", ".join(sorted(run.model_configs)) or "-"

    scores_by_case: dict[str, list[ScoreRecord]] = {}
    for score in scores:
        scores_by_case.setdefault(score.case_id, []).append(score)

    lines: list[str] = [
        f"# Eval run `{run.id}`",
        "",
        "## Header",
        "",
        f"- **Suite**: `{run.suite_name}` (version `{run.suite_version}`)",
        f"- **Dataset hash**: `{run.suite_hash}`",
        f"- **Model**: `{model_names}`",
        f"- **Status**: `{run.status}`",
        f"- **Started**: {_fmt_time(run.started_at)}",
        f"- **Finished**: {_fmt_time(run.finished_at)}",
        f"- **Duration**: {summary['duration_seconds']:.2f}s",
        "",
        "## Summary",
        "",
        f"- **Cases**: {summary['total_cases']}",
        f"- **Scored cases**: {summary['scored_cases']}",
        f"- **Errors**: {summary['errors']}",
        f"- **Mean score**: {_fmt_score(summary['mean_score'])}",
        f"- **Min score**: {_fmt_score(summary['min_score'])}",
        f"- **Max score**: {_fmt_score(summary['max_score'])}",
        f"- **Cost**: ${summary['cost_usd']:.4f}",
        "",
        "## Cases",
        "",
    ]

    if not cases:
        lines.extend(["_No case results were recorded._", ""])
    for case in sorted(cases, key=lambda item: item.case_index):
        lines.extend(_case_lines(case, scores_by_case))

    analyses = evaluation_report.analyses if evaluation_report is not None else []
    if analyses:
        lines.extend(["## Analyses", ""])
        for analysis in analyses:
            lines.extend(_analysis_lines(analysis))

    lines.extend(
        [
            "## Footer",
            "",
            f"- **Run id**: `{run.id}`",
            f"- **Case results**: {len(cases)}",
            f"- **Scores**: {len(scores)}",
            "",
        ]
    )
    return "\n".join(lines)


def write_run_markdown(
    run: RunRecord,
    cases: Sequence[CaseRecord],
    scores: Sequence[ScoreRecord],
    path: Path,
    *,
    evaluation_report: EvaluationReport[Any, Any, Any] | None = None,
) -> Path:
    """Write a run's Markdown report to disk.

    Args:
        run: The run record.
        cases: The run's case results.
        scores: The run's scores.
        path: Where to write the report. Parent directories are created.
        evaluation_report: The engine's pydantic-evals report, passed
            through to :func:`render_run_markdown`.

    Returns:
        The path written.

    Raises:
        EvalStorageError: If the report cannot be written.
    """
    document = render_run_markdown(
        run, cases, scores, evaluation_report=evaluation_report
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(document, encoding="utf-8")
    except OSError as exc:
        raise EvalStorageError(
            f"cannot write eval report at {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    return path


__all__ = [
    "default_report_path",
    "render_run_markdown",
    "write_run_markdown",
]
