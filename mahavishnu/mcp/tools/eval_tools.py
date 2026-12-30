"""MCP tools for the model-evaluation subsystem (REQ-EVAL-005).

Three tools, registered as a profile-gated group:

- ``eval_register_dataset`` — load a JSONL dataset and describe it.
- ``eval_run_suite`` — run a dataset against a model backend and score it.
- ``eval_get_run`` — fetch a persisted run's record, cases, and scores.

**The tools bypass ``EvalPool``.** They call
:class:`~mahavishnu.core.eval.engine.EvalEngine` directly. The eval pool
is registered so eval is discoverable through the pool machinery and can
route eval work across pools later; routing a tool run through it would
add a pool round-trip without adding a capability.

There are two ``enabled`` checks, and they do different jobs:

1. **At registration** — when evaluation is off the group is not
   registered at all, so the tools are absent from ``tools/list``.
2. **In each body** — a server that started with evaluation on and had
   it turned off mid-flight returns ``{"status": "error", "error":
   "evaluation disabled"}`` rather than running an unbudgeted suite.

Every tool body delegates to a module-level ``_do_*`` helper so the
complexity budget is spread across three small bodies and three small
helpers rather than concentrated in one long function.

**Lazy imports.** ``pydantic-ai`` and ``pydantic-evals`` live only in the
optional ``ai`` group, and this module is imported at MCP server startup.
Every eval-engine import therefore lives inside a function body, and the
registrar refuses to register when those packages are absent.
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import math
from typing import TYPE_CHECKING, Any

from ...core.errors import (
    EvalDatasetLoadError,
    EvalEngineError,
    EvalScoringError,
    EvalStorageError,
)
from ...core.eval.paths import resolve_dataset_path
from ...core.eval.storage_backends import build_storage
from ..eval_feed import record_eval_cycle, record_eval_error

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from fastmcp import FastMCP
    from pydantic_evals.evaluators import Evaluator, ReportEvaluator

logger = logging.getLogger(__name__)

# req: REQ-EVAL-005

#: The eval errors a tool body reports by name rather than as an
#: opaque "internal error".
_EVAL_ERRORS = (
    EvalDatasetLoadError,
    EvalScoringError,
    EvalStorageError,
    EvalEngineError,
)

#: The payload a tool returns when evaluation is turned off.
_DISABLED = {"status": "error", "error": "evaluation disabled"}


def register_eval_tools(server: FastMCP) -> bool:
    """Register the eval tool group.

    Args:
        server: The FastMCP server to register on.

    Returns:
        Whether the tools were registered: ``False`` when evaluation is
        disabled or the optional eval dependencies are unavailable.
    """
    from ...core.eval.settings import get_eval_settings

    if not get_eval_settings().enabled:
        logger.info("Eval tools not registered: evaluation is disabled")
        return False

    try:
        importlib.import_module("mahavishnu.core.eval.engine")
    except ImportError as exc:
        logger.warning("Eval tools not registered: %s", exc)
        return False

    @server.tool(
        name="eval_register_dataset",
        description=(
            "Load an evaluation dataset (JSONL) and describe it: name, "
            "version, case count, and content hash. Use it to check a "
            "dataset before spending budget on it."
        ),
    )
    async def eval_register_dataset(path: str) -> dict[str, Any]:
        """Load a dataset and return its metadata.

        Args:
            path: Path to the JSONL dataset.

        Returns:
            The dataset's metadata, or an error dict.
        """
        return await _guarded(
            lambda: _do_register_dataset(path),
            action_name="register_dataset",
        )

    @server.tool(
        name="eval_run_suite",
        description=(
            "Run an evaluation suite: load a JSONL dataset, call a model "
            "backend for every case, score the outputs, and persist the "
            "run. Returns the run id, status, and summary."
        ),
    )
    async def eval_run_suite(
        suite: str,
        model: str = "",
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Run a suite against a model backend.

        Args:
            suite: Path to the JSONL dataset to run.
            model: The model backend name (for example
                ``mahavishnu.mock``). Empty means the configured default.
            params: Optional overrides — ``budget_usd``, ``scorers``
                (a list of scorer names, or a comma-separated string),
                ``report_evaluators`` (report-level evaluator names),
                and ``max_tokens``. The budget and the token ceiling are
                clamped down to the operator's settings. There is no
                concurrency override: the engine runs the cases of a
                suite one at a time so the cost guard is exact.

        Returns:
            The run's status, id, and summary, or an error dict.
        """
        return await _guarded(
            lambda: _do_run_suite(suite, model, params),
            action_name="run_suite",
        )

    @server.tool(
        name="eval_get_run",
        description=(
            "Fetch a persisted evaluation run: its record, every case "
            "result, and every score."
        ),
    )
    async def eval_get_run(run_id: str) -> dict[str, Any]:
        """Fetch a run's details.

        Args:
            run_id: The run id returned by ``eval_run_suite``.

        Returns:
            The run's details, or an error dict.
        """
        return await _guarded(
            lambda: _do_get_run(run_id),
            action_name="get_run",
        )

    logger.info("Registered 3 eval tools with MCP server")
    return True


async def _guarded(
    action: Callable[[], Awaitable[dict[str, Any]]],
    *,
    action_name: str,
) -> dict[str, Any]:
    """Run an action and convert any failure into an error dict.

    The health feed's error counter is bumped on every failure so an
    operator watching ``/health`` sees the eval subsystem degrade rather
    than silently stop working.

    Args:
        action: A zero-argument callable returning the result dict.
        action_name: The action's name, used in the log line.

    Returns:
        The action's result, or an error dict.
    """
    try:
        return await action()
    except _EVAL_ERRORS as exc:
        record_eval_error()
        _log_failure(action_name, exc, event="failed")
        return {
            "status": "error",
            "error": str(exc),
            "error_type": type(exc).__name__,
            # The structured context -- a run id, the case counts, the
            # available extension points -- is what tells a client
            # which knob to turn. The details carry structure only;
            # the failing layer's own text is logged, not returned.
            "details": exc.details,
        }
    except Exception as exc:  # noqa: BLE001 — mcp_tool_handler: final fallback; the tool must not raise
        record_eval_error()
        _log_failure(action_name, exc, event="unexpected_error")
        return {
            "status": "error",
            "error": "internal error",
            "error_type": type(exc).__name__,
        }


def _log_failure(action_name: str, exc: BaseException, *, event: str) -> None:
    """Log a tool failure without attaching raw text or a traceback.

    The failing layer's text is untrusted input and the logging pipeline
    does not redact it, so the house ``logger.exception`` is deliberately
    not used here: it would attach the raw message and traceback (and the
    ``__cause__`` chain an engine error carries). The failure is classified
    instead, and the traceback is redacted through the repo's own
    credential redactor and logged at debug level only.

    Args:
        action_name: The tool action's name, used in the log line.
        exc: The exception that was caught.
        event: The failure event suffix (``failed`` or ``unexpected_error``).
    """
    logger.error(
        "eval.%s.%s error_type=%s",
        action_name,
        event,
        type(exc).__name__,
    )
    if logger.isEnabledFor(logging.DEBUG):
        from ...core.eval.engine import _redacted_traceback

        logger.debug(
            "eval.%s.%s_detail detail=%s",
            action_name,
            event,
            _redacted_traceback(exc),
        )


async def _do_register_dataset(path: str) -> dict[str, Any]:
    """Load a dataset and describe it.

    Args:
        path: Path to the JSONL dataset.

    Returns:
        The dataset's metadata.
    """
    from ...core.eval.loaders.jsonl import JsonlDatasetLoader
    from ...core.eval.settings import get_eval_settings

    settings = get_eval_settings()
    if not settings.enabled:
        return dict(_DISABLED)
    _require_loader(settings.default_dataset_loader)
    dataset = await JsonlDatasetLoader().load(
        resolve_dataset_path(path, settings.dataset_root)
    )
    return {
        "status": "ok",
        "name": dataset.name,
        "version": dataset.version,
        "cases": len(dataset.cases),
        "content_hash": dataset.content_hash,
    }


async def _do_run_suite(
    suite: str,
    model: str,
    params: dict[str, Any] | None,
) -> dict[str, Any]:
    """Run a suite and persist the run.

    Args:
        suite: Path to the JSONL dataset to run.
        model: The model backend name. Empty means the default.
        params: Optional overrides.

    Returns:
        The run's status, id, summary, and the filename of the Markdown
        report the run wrote under the store's reports directory.
    """
    from ...core.eval.engine import (
        DEFAULT_MAX_TOKENS,
        CostBudget,
        EvalEngine,
        EvalSuite,
        ModelConfig,
    )
    from ...core.eval.loaders.jsonl import JsonlDatasetLoader
    from ...core.eval.model_backends import build_model_backend
    from ...core.eval.settings import get_eval_settings

    settings = get_eval_settings()
    if not settings.enabled:
        return dict(_DISABLED)
    overrides = params or {}
    backend_name = model or settings.default_model_backend
    _require_loader(settings.default_dataset_loader)

    dataset = await JsonlDatasetLoader().load(
        resolve_dataset_path(suite, settings.dataset_root)
    )
    scorer_names = _name_list(overrides.get("scorers"), settings.default_scorers)
    evaluators = _build_scorers(scorer_names)
    report_evaluator_names = _name_list(
        overrides.get("report_evaluators"), settings.report_evaluators
    )
    model_config = ModelConfig(
        name=backend_name,
        max_tokens=max(
            1,
            int(
                _clamped(
                    overrides.get("max_tokens", DEFAULT_MAX_TOKENS),
                    settings.max_tokens_per_call,
                )
            ),
        ),
        input_cost_per_1k_tokens=settings.model_input_cost_per_1k_tokens,
        output_cost_per_1k_tokens=settings.model_output_cost_per_1k_tokens,
    )
    eval_suite = EvalSuite(
        name=dataset.name,
        version=dataset.version,
        dataset=dataset,
        evaluators=evaluators,
        report_evaluators=_build_report_evaluators(report_evaluator_names),
        model=model_config,
        cost_budget=CostBudget(
            max_usd=_clamped(
                overrides.get("budget_usd", settings.cost_budget_per_run),
                settings.cost_budget_per_run,
            ),
        ),
    )

    storage = build_storage(settings.default_storage, settings.db_path)
    try:
        engine = EvalEngine(
            storage=storage,
            model_backend=build_model_backend(backend_name, model_config),
            settings=settings,
        )
        result = await engine.run_suite(eval_suite)
        record_eval_cycle(case_count=result.summary["total_cases"])

        details = await storage.get_run(result.run_id)
        report_path = None
        if details is not None:
            from ...core.eval.report import default_report_path, write_run_markdown

            report_path = default_report_path(settings.db_path, result.run_id)
            await asyncio.to_thread(
                write_run_markdown,
                details.run,
                details.case_results,
                details.scores,
                report_path,
                evaluation_report=engine.last_report,
            )
    finally:
        await storage.close()

    return {
        "status": result.status,
        "run_id": result.run_id,
        "summary": dict(result.summary),
        # The report's filename, not the server's absolute path: the
        # report lives at <store dir>/reports/<name>.
        "report_path": report_path.name if report_path is not None else None,
    }


async def _do_get_run(run_id: str) -> dict[str, Any]:
    """Fetch a persisted run's details.

    Args:
        run_id: The run id.

    Returns:
        The run's record, case results, and scores.

    Raises:
        EvalStorageError: If no such run exists.
    """
    from ...core.eval.settings import get_eval_settings

    settings = get_eval_settings()
    if not settings.enabled:
        return dict(_DISABLED)
    storage = build_storage(settings.default_storage, settings.db_path)
    try:
        details = await storage.get_run(run_id)
    finally:
        await storage.close()
    if details is None:
        raise EvalStorageError(
            f"no evaluation run with id {run_id!r}",
            details={"run_id": run_id},
        )
    return {
        "status": details.run.status,
        "run_id": details.run.id,
        "summary": dict(details.run.summary),
        "case_results": [case.model_dump(mode="json") for case in details.case_results],
        "scores": [score.model_dump(mode="json") for score in details.scores],
    }


def _clamped(value: Any, ceiling: float) -> float:
    """Clamp a caller-supplied limit to the operator's ceiling.

    A caller may *lower* a limit -- a smaller budget is safer, a smaller
    token ceiling is cheaper -- but never raise one. Without the clamp
    the operator's budget is a suggestion any client can overrule.

    A value that is not a finite number is rejected outright rather
    than clamped: ``nan`` would defeat every comparison it takes part
    in, and ``inf`` is a way of asking for no limit at all.

    Args:
        value: The caller-supplied value.
        ceiling: The operator's ceiling.

    Returns:
        The value the run is held to.
    """
    try:
        requested = float(value)
    except TypeError, ValueError:
        return ceiling
    if not math.isfinite(requested):
        return ceiling
    return max(0.0, min(requested, ceiling))


def _build_scorers(names: list[str]) -> list[Evaluator]:
    """Instantiate the named evaluators.

    Args:
        names: The scorer names to instantiate.

    Returns:
        The instantiated evaluators.

    Raises:
        EvalScoringError: If a name is not published.
    """
    from ...core.eval.evaluators import build_evaluators

    return build_evaluators(names)


def _name_list(raw: Any, default: list[str]) -> list[str]:
    """Normalize a caller-supplied list of names.

    A JSON client may send a comma-separated string where a list is
    documented; iterating a string would walk its characters. ``None``
    means the configured default.

    Args:
        raw: The caller-supplied value, or ``None``.
        default: The configured default.

    Returns:
        The list of names.
    """
    if raw is None:
        return list(default)
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    return [str(name) for name in raw]


def _build_report_evaluators(names: list[str]) -> list[ReportEvaluator]:
    """Instantiate the named report-level evaluators.

    Args:
        names: The report-evaluator names to instantiate.

    Returns:
        The instantiated report-level evaluators.

    Raises:
        EvalEngineError: If a name is not published.
    """
    from ...core.eval.report_evaluators import build_report_evaluators

    return build_report_evaluators(names)


def _require_loader(name: str) -> None:
    """Refuse a dataset loader name other than the JSONL loader."""
    from ...core.eval.loaders.jsonl import JSONL_LOADER_NAME

    if name != JSONL_LOADER_NAME:
        raise EvalDatasetLoadError(
            f"unknown dataset loader {name!r}; available: {JSONL_LOADER_NAME}",
            details={"kind": "dataset loader", "name": name},
        )


__all__ = ["register_eval_tools"]
