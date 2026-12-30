"""CLI for the model-evaluation subsystem (REQ-EVAL-010).

The MCP tool group (:func:`mahavishnu.mcp.tools.eval_tools.register_eval_tools`)
is the surface an agent uses. This module is the surface an *operator*
uses: a scriptable command line that runs a dataset, persists the run,
and writes the Markdown report.

Commands:
    mahavishnu eval run-suite --suite docs/eval/dogfood-v0.jsonl
    mahavishnu eval list-runs --limit 10
    mahavishnu eval show-run <run-id>

**``--model`` names a backend, not a model.** The fleet publishes backend
names (``mahavishnu.mock``, ``mahavishnu.openai_compatible``) through
:mod:`mahavishnu.core.eval.model_backends`. ``DeepSeek-Flash`` is a model
*name*; it is what a backend is asked to call, not a backend. Omitting the
option uses ``EvalSettings.default_model_backend`` (the same setting the
MCP tools and the eval pool honour); its default is ``mahavishnu.mock``,
which needs no credential and echoes the prompt back -- useful for
checking that a dataset loads and runs, useless for judging a model.

**``EvalSettings.enabled`` gates this CLI.** A deployment that turns
evaluation off expects no suites to run on any surface, so a disabled
setting refuses the command before it loads the dataset or spends budget.
"""

from __future__ import annotations

# typer resolves the command's annotations at runtime
# (annotationlib.get_annotations), so a TYPE_CHECKING-only ``Path``
# raises NameError when the command is registered. Verified 2026-11-06
# with typer 0.27.3.
from pathlib import Path  # noqa: TC003
from typing import TYPE_CHECKING

import typer

from mahavishnu.core.async_patterns import run_sync
from mahavishnu.core.errors import (
    EvalEngineError,
    EvalScoringError,
    EvalStorageError,
)

if TYPE_CHECKING:
    from pydantic_ai.models import Model
    from pydantic_evals.evaluators import Evaluator, ReportEvaluator
    from pydantic_evals.reporting import EvaluationReport

    from mahavishnu.core.eval.engine import EvalRunResult, ModelConfig
    from mahavishnu.core.eval.settings import EvalSettings
    from mahavishnu.core.eval.storage import (
        EvalStorage,
        RunDetails,
        RunRecord,
    )

eval_app = typer.Typer(
    name="eval",
    help="Model evaluation commands (mirrors the eval_* MCP tools).",
)


def _settings() -> EvalSettings:
    """Return the eval settings.

    The import is deferred so the module imports cleanly before the
    eval package is loaded.
    """
    from mahavishnu.core.eval.settings import get_eval_settings

    return get_eval_settings()


def _scorer_names(requested: str) -> list[str]:
    """Parse the ``--scorers`` option.

    Args:
        requested: A comma-separated list of scorer names. Empty means
            the configured defaults.

    Returns:
        The scorer names to use.
    """
    if not requested.strip():
        return list(_settings().default_scorers)
    return [name.strip() for name in requested.split(",") if name.strip()]


def _build_scorers(names: list[str]) -> list[Evaluator]:
    """Instantiate the named evaluators.

    Args:
        names: The evaluator names.

    Returns:
        The evaluator instances.

    Raises:
        typer.BadParameter: If a name is not published.
    """
    from mahavishnu.core.eval.evaluators import build_evaluators

    try:
        return build_evaluators(names)
    except EvalScoringError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _report_evaluator_names(requested: str) -> list[str]:
    """Parse the ``--report-evaluators`` option.

    Args:
        requested: A comma-separated list of report-evaluator names. Empty
            means the configured defaults.

    Returns:
        The report-evaluator names to use.
    """
    if not requested.strip():
        return list(_settings().report_evaluators)
    return [name.strip() for name in requested.split(",") if name.strip()]


def _build_report_evaluators(names: list[str]) -> list[ReportEvaluator]:
    """Instantiate the named report-level evaluators.

    Args:
        names: The report-evaluator names.

    Returns:
        The report-evaluator instances.

    Raises:
        typer.BadParameter: If a name is not published.
    """
    from mahavishnu.core.eval.report_evaluators import build_report_evaluators

    try:
        return build_report_evaluators(names)
    except EvalEngineError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _build_storage() -> EvalStorage:
    """Build the configured run store.

    ``SqliteEvalStorage`` is obtained by direct construction; the
    ``mahavishnu.eval.storage`` entry-point group was removed in Phase F.

    Returns:
        The storage instance.

    Raises:
        typer.BadParameter: If the configured storage is not published.
    """
    from mahavishnu.core.eval.storage_backends import build_storage

    settings = _settings()
    try:
        return build_storage(settings.default_storage, settings.db_path)
    except EvalStorageError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _build_backend(name: str, model_config: ModelConfig) -> Model:
    """Build the named model backend.

    Args:
        name: The backend name.
        model_config: The configured model metadata.

    Returns:
        The pydantic-ai model.

    Raises:
        typer.BadParameter: If the name is not published.
    """
    from mahavishnu.core.eval.model_backends import build_model_backend

    try:
        return build_model_backend(name, model_config)
    except EvalEngineError as exc:
        raise typer.BadParameter(str(exc)) from exc


async def _run_suite_async(
    suite_path: Path,
    backend_name: str,
    budget: float | None,
    scorer_names: list[str],
    report_evaluator_names: list[str],
) -> tuple[EvalRunResult, RunDetails, EvaluationReport | None]:
    """Run a suite and persist it.

    Args:
        suite_path: The JSONL dataset to run.
        backend_name: The model backend to run it against, or empty for
            the configured ``default_model_backend``.
        budget: The per-run cost cap, or ``None`` for the configured one.
        scorer_names: The evaluators to apply.
        report_evaluator_names: The report-level evaluators to apply.

    Returns:
        The run's result, its persisted details, and the engine's
        pydantic-evals report. All come from one event loop and one storage
        instance: the store keeps a live SQLite connection, and opening a
        second one in a second loop to re-read the run the first one just
        wrote would be two connections to the same file for no reason.
    """
    from mahavishnu.core.eval.engine import (
        DEFAULT_MAX_TOKENS,
        CostBudget,
        EvalEngine,
        EvalSuite,
        ModelConfig,
    )
    from mahavishnu.core.eval.loaders.jsonl import (
        JSONL_LOADER_NAME,
        JsonlDatasetLoader,
    )

    settings = _settings()
    if not settings.enabled:
        raise typer.BadParameter(
            "evaluation is disabled; set EvalSettings.enabled to true to run "
            "eval suites"
        )
    if settings.default_dataset_loader != JSONL_LOADER_NAME:
        raise typer.BadParameter(
            f"unknown dataset loader {settings.default_dataset_loader!r}; "
            f"available: {JSONL_LOADER_NAME}"
        )
    backend_name = backend_name or settings.default_model_backend
    dataset = await JsonlDatasetLoader().load(suite_path)

    model_config = ModelConfig(
        name=backend_name,
        max_tokens=max(1, min(DEFAULT_MAX_TOKENS, settings.max_tokens_per_call)),
        input_cost_per_1k_tokens=settings.model_input_cost_per_1k_tokens,
        output_cost_per_1k_tokens=settings.model_output_cost_per_1k_tokens,
    )
    eval_suite = EvalSuite(
        name=dataset.name,
        version=dataset.version,
        dataset=dataset,
        evaluators=_build_scorers(scorer_names),
        report_evaluators=_build_report_evaluators(report_evaluator_names),
        model=model_config,
        cost_budget=CostBudget(
            max_usd=settings.cost_budget_per_run if budget is None else budget,
        ),
    )
    storage = _build_storage()
    try:
        engine = EvalEngine(
            storage=storage,
            model_backend=_build_backend(backend_name, model_config),
            settings=settings,
        )
        result = await engine.run_suite(eval_suite)
        details = await storage.get_run(result.run_id)
        if details is None:
            raise EvalStorageError(
                f"the run {result.run_id!r} vanished from the run store",
                details={"run_id": result.run_id},
            )
        report = engine.last_report
    finally:
        await storage.close()
    return result, details, report


@eval_app.command("run-suite")
def run_suite(
    suite: Path = typer.Option(
        ...,
        "--suite",
        exists=True,
        dir_okay=False,
        help="Path to the JSONL dataset to run.",
    ),
    model: str = typer.Option(
        "",
        "--model",
        help=(
            "Model *backend* name from the eval registry "
            "(mahavishnu.mock, ...). Not a model name. Defaults to "
            "eval.default_model_backend."
        ),
    ),
    budget: float | None = typer.Option(
        None,
        "--budget",
        help="Per-run cost cap in USD. Defaults to the configured budget.",
    ),
    scorers: str = typer.Option(
        "",
        "--scorers",
        help=(
            "Comma-separated scorer names. Defaults to the configured "
            "scorers (mahavishnu.contains)."
        ),
    ),
    report_evaluators: str = typer.Option(
        "",
        "--report-evaluators",
        help=(
            "Comma-separated report-level evaluator names (for example "
            "mahavishnu.confusion_matrix). Defaults to eval.report_evaluators."
        ),
    ),
    report_dir: Path | None = typer.Option(
        None,
        "--report-dir",
        help="Where to write the Markdown report. Defaults to <run store>/reports.",
    ),
) -> None:
    """Run a dataset against a model backend and write the report."""
    from mahavishnu.core.eval.report import default_report_path, write_run_markdown

    if budget is not None and budget < 0.0:
        raise typer.BadParameter("--budget must be >= 0")
    scorer_names = _scorer_names(scorers)
    report_evaluator_names = _report_evaluator_names(report_evaluators)
    result, details, evaluation_report = run_sync(
        _run_suite_async(
            suite,
            model,
            budget,
            scorer_names,
            report_evaluator_names,
        )
    )
    summary = result.summary

    if report_dir is not None:
        report_path = report_dir / f"{result.run_id}.md"
    else:
        report_path = default_report_path(_settings().db_path, result.run_id)
    write_run_markdown(
        details.run,
        details.case_results,
        details.scores,
        report_path,
        evaluation_report=evaluation_report,
    )

    typer.echo(f"run_id:   {result.run_id}")
    typer.echo(f"status:   {result.status}")
    typer.echo(f"cases:    {summary['total_cases']}")
    typer.echo(f"scored:   {summary['scored_cases']}")
    typer.echo(f"errors:   {summary['errors']}")
    mean_score = summary["mean_score"]
    mean_text = "-" if mean_score is None else f"{mean_score:.3f}"
    typer.echo(f"mean:     {mean_text}")
    typer.echo(f"cost_usd: {summary['cost_usd']:.4f}")
    typer.echo(f"report:   {report_path}")


async def _fetch_details(run_id: str) -> RunDetails | None:
    """Fetch a run with its cases and scores.

    Args:
        run_id: The run id.

    Returns:
        The run details, or ``None`` if the run cannot be read.
    """
    storage = _build_storage()
    try:
        return await storage.get_run(run_id)
    finally:
        await storage.close()


@eval_app.command("list-runs")
def list_runs(
    limit: int = typer.Option(10, "--limit", min=1, help="How many runs to list."),
) -> None:
    """List the most recent evaluation runs."""
    runs = run_sync(_list_runs_async(limit))
    if not runs:
        typer.echo("no evaluation runs recorded")
        return
    for run in runs:
        typer.echo(
            f"{run.id}  {run.status:<16} {run.suite_name:<24} "
            f"{run.started_at.isoformat()}"
        )


async def _list_runs_async(limit: int) -> list[RunRecord]:
    """Fetch the most recent runs.

    Args:
        limit: How many runs to fetch.

    Returns:
        The runs, newest first.
    """
    storage = _build_storage()
    try:
        return await storage.list_runs(limit=limit)
    finally:
        await storage.close()


@eval_app.command("show-run")
def show_run(
    run_id: str = typer.Argument(..., help="The run id to show."),
) -> None:
    """Show one evaluation run's details."""
    details = run_sync(_fetch_details(run_id))
    if details is None:
        typer.echo(f"no evaluation run with id {run_id!r}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"run_id:   {details.run.id}")
    typer.echo(f"suite:    {details.run.suite_name} ({details.run.suite_version})")
    typer.echo(f"status:   {details.run.status}")
    typer.echo(f"cases:    {len(details.case_results)}")
    typer.echo(f"scores:   {len(details.scores)}")


def add_eval_commands(app: typer.Typer) -> None:
    """Register the eval sub-app on the main CLI app.

    Args:
        app: The main Typer app to attach to.
    """
    app.add_typer(eval_app, name="eval")


__all__ = ["add_eval_commands", "eval_app"]
