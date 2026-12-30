"""The eval engine — the primitive that runs a suite against a model (REQ-EVAL-003).

The engine composes the fleet's content-addressed :class:`Dataset`, the
upstream pydantic-evals evaluation loop, pydantic-ai's model layer, and the
fleet's SQLite run store into a scored, persisted, queryable run. It is
deliberately **not** an ``OrchestratorAdapter`` subclass: the adapter contract
is ``(task, repos) -> dict`` and the eval contract is ``(suite, model_config,
budget) -> EvalRunResult``, and forcing eval through the adapter signature
would be dishonest about both.

Cases are evaluated by upstream ``Dataset.evaluate()``. The task callable
calls the model through a pydantic-ai :class:`~pydantic_ai.models.Model`
via an :class:`~pydantic_ai.Agent`; evaluators are upstream pydantic-evals
evaluators. The fleet keeps the cost budget (upstream's ``cost_limit`` cannot
price a custom OpenAI-compatible endpoint — plan §4.2.3), the SQLite tables,
the ``EvalRunResult`` envelope, and the Markdown report.

**Span cardinality (REQ-EVAL-011).** The ``eval.run_suite`` span carries a
closed, fixed set of attribute keys. Per-case data lives in the run store,
not in span attributes — the v7 substrate's cardinality alarm fires on any
key outside :data:`SPAN_ATTRIBUTE_KEYS`.
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
import logging
import time
import traceback
from typing import TYPE_CHECKING, Any, Literal
from uuid import uuid7

import httpx as httpx_plain
import httpx2 as httpx
from opentelemetry import trace
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent, UsageLimits
from pydantic_ai.settings import ModelSettings
from pydantic_evals import Case, set_eval_attribute
from pydantic_evals.evaluators import (
    Evaluator,
    ReportEvaluator,
)
from pydantic_evals.lifecycle import CaseLifecycle

from mahavishnu.core.errors import EvalEngineError, MahavishnuError
from mahavishnu.core.eval.dataset import Dataset
from mahavishnu.core.eval.model_backends import MOCK_BACKEND_NAME
from mahavishnu.core.eval.storage import (
    CaseRecord,
    EvalSummary,
    RunRecord,
    ScoreRecord,
)

if TYPE_CHECKING:
    from pydantic_ai.models import Model
    from pydantic_evals.reporting import (
        EvaluationReport,
        ReportCase,
        ReportCaseFailure,
    )

    from mahavishnu.core.eval.settings import EvalSettings
    from mahavishnu.core.eval.storage import EvalStorage

logger = logging.getLogger(__name__)

#: HTTP errors a pluggable model or storage can raise through either the
#: repo-standard ``httpx2`` (aliased ``httpx``) or plain ``httpx`` used by
#: third-party provider SDKs.
_HTTP_ERRORS: tuple[type[Exception], ...] = (
    httpx.HTTPError,
    httpx.InvalidURL,
    httpx_plain.HTTPError,
    httpx_plain.InvalidURL,
)

#: Failures from a pluggable eval extension point (model, evaluator, storage):
#: implementations can raise core errors, HTTP/URL, lazy-import, I/O, runtime,
#: and malformed-data type/value/lookup/attribute errors — classify them.
_PLUGIN_ERRORS: tuple[type[Exception], ...] = (
    *_HTTP_ERRORS,
    MahavishnuError,
    ImportError,
    OSError,
    RuntimeError,
    ValueError,
    TypeError,
    LookupError,
    AttributeError,
)

#: The default per-call output cap a ``ModelConfig`` asks for; the operator's
#: ``max_tokens_per_call`` clamps it down, never up.
DEFAULT_MAX_TOKENS = 1024

#: Per-case attribute keys the task callable records on the upstream report.
_ATTR_INPUT_TOKENS = "eval_input_tokens"
_ATTR_OUTPUT_TOKENS = "eval_output_tokens"
_ATTR_COST_USD = "eval_cost_usd"

# req: REQ-EVAL-002, REQ-EVAL-003

_tracer = trace.get_tracer(__name__)


class _BudgetExhaustedError(RuntimeError):
    """Raised by the task callable when the USD budget cannot fund a case."""


@cache
def _credential_redactor() -> Any:
    """Return the process-wide credential redactor, built once."""
    from mahavishnu.core.secure_logging import CredentialRedactor

    return CredentialRedactor()


def _redact(text: str) -> str:
    """Redact credentials from untrusted text."""
    return _credential_redactor().redact_string(text)


def _redacted_traceback(exc: BaseException) -> str:
    """Format an exception's traceback with credentials redacted.

    Args:
        exc: The exception to format.

    Returns:
        The formatted traceback, with credentials redacted.
    """
    text = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    return _redact(text)


def _redacted_message(exc: BaseException) -> str:
    """Format an exception's message with credentials redacted.

    Args:
        exc: The exception whose message to format.

    Returns:
        The exception's message, with credentials redacted.
    """
    return _redact(str(exc))


#: The closed set of attribute keys the ``eval.run_suite`` span may carry.
#: REQ-EVAL-011: this keyspace is fixed and closed. Per-case keys
#: (``eval.case_id``, ``eval.prompt_hash``, ``eval.case.*``) are never
#: emitted — the v7 substrate's cardinality alarm would fire on them.
SPAN_ATTRIBUTE_KEYS = frozenset(
    {
        "eval.suite_name",
        "eval.model",
        "eval.case_count",
        "eval.cost_usd",
        "eval.duration_ms",
        "eval.outcome",
        "eval.total_input_tokens",
        "eval.total_output_tokens",
    }
)


class ModelConfig(BaseModel):
    """Identifies the model a run uses and prices its tokens.

    Pricing is per 1000 tokens. The defaults are zero — the mock backend
    is free — so a run only spends budget when the operator has priced
    the model. The fleet's own pricing table stays: upstream's
    ``cost_limit`` needs a ``ModelProfile`` price and computes ``None``
    for a custom OpenAI-compatible endpoint (plan §4.2.3).
    """

    model_config = ConfigDict(extra="forbid")

    name: str = "mahavishnu.mock"
    max_tokens: int = Field(default=DEFAULT_MAX_TOKENS, gt=0)
    model_id: str = "MiniMax-M4"
    base_url: str | None = None
    input_cost_per_1k_tokens: float = Field(default=0.0, ge=0.0)
    output_cost_per_1k_tokens: float = Field(default=0.0, ge=0.0)


class CostBudget(BaseModel):
    """The per-run cost cap and the per-call request cap.

    The USD cap stays fleet-side. ``max_requests`` wraps upstream's
    ``UsageLimits.request_limit`` for the per-call request cap upstream
    adds.

    There is deliberately no ``max_concurrency`` field: cases run one at a
    time so the USD budget guard is exact (spend is checked before every
    case). A concurrency knob the engine never honours would be a knob that
    lies.
    """

    model_config = ConfigDict(extra="forbid")

    max_usd: float = Field(default=5.0, ge=0.0)
    max_requests: int | None = None


class EvalSuite(BaseModel):
    """A dataset plus the model, evaluators, and budget to run it with.

    The model configuration is the field ``model``, not ``model_config``:
    ``model_config`` is Pydantic v2's reserved name for a model's
    configuration and cannot be used as a field name.

    ``report_evaluators`` is opt-in (empty by default): a report-level
    evaluator is only meaningful over a closed label set. A confusion
    matrix over open-ended answers makes every distinct answer its own
    class and renders a vacuous k × k table in every report.
    """

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    name: str
    version: str = "v0"
    dataset: Dataset
    evaluators: list[Evaluator[Any, Any, Any]] = Field(default_factory=list)
    report_evaluators: list[ReportEvaluator[Any, Any, Any]] = Field(
        default_factory=list
    )
    model: ModelConfig = Field(default_factory=ModelConfig)
    cost_budget: CostBudget = Field(default_factory=CostBudget)


class EvalRunResult(BaseModel):
    """The outcome of one suite run."""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    status: Literal["completed", "budget_exceeded", "failed"]
    finished_at: datetime
    summary: EvalSummary


@dataclass
class _RunOutcome:
    """What the engine observed while running a suite's cases."""

    result: EvalRunResult
    input_tokens: int = 0
    output_tokens: int = 0
    spent_usd: float = 0.0
    budget_skipped: bool = False
    case_results: list[CaseRecord] = field(default_factory=list)
    scores: list[ScoreRecord] = field(default_factory=list)


@dataclass
class _EvaluationOutcome:
    """The upstream evaluation report plus the budget-skipped case names."""

    report: EvaluationReport[str, str, dict[str, Any]]
    budget_skipped_cases: set[str] = field(default_factory=set)
    unidentified_budget_skips: int = 0


#: The report name of the case whose task is currently executing. Set by
#: :class:`_CaseIdentityLifecycle` in the same asyncio task as the task
#: call, so the budget guard records the skipped case's identity rather
#: than its input text — which two cases may share.
_current_case_name: ContextVar[str | None] = ContextVar(
    "mahavishnu_eval_case_name",
    default=None,
)


class _CaseIdentityLifecycle(CaseLifecycle[str, str, dict[str, Any]]):
    """Publish a case's report name to the running task callable."""

    def __init__(
        self,
        case: Case[str, str, dict[str, Any]],
        report_name: str,
    ) -> None:
        super().__init__(case)
        self._report_name = report_name

    async def setup(self) -> None:
        _current_case_name.set(self._report_name)


def _report_names(
    cases: list[Case[str, str, dict[str, Any]]],
) -> dict[int, str]:
    """Map each case's object identity to the name upstream reports it by.

    Mirrors ``pydantic_evals.Dataset._build_tasks_to_run``: a named case
    reports its name; an unnamed one reports ``Case <1-based index>``.
    Computed once as an ``id(case)`` map, so the lifecycle and the persist
    pass agree on every case without a linear scan per case.
    """
    return {
        id(case): case.name or f"Case {index}"
        for index, case in enumerate(cases, start=1)
    }


def _kind_for(name: str) -> str:
    """Map an evaluator's published name to the score's ``kind``."""
    if name.endswith("exact_match"):
        return "exact_match"
    if name.endswith("contains"):
        return "contains"
    if name.endswith("llm_judge"):
        return "llm_judge"
    return "evaluator"


def _string_output(output: Any) -> str:
    """Render a model output as the string the run store persists."""
    return output if isinstance(output, str) else str(output)


class EvalEngine:
    """Runs a suite against a model and records every result.

    Args:
        storage: Where runs, case results, and scores are written.
        model_backend: The pydantic-ai model the suite runs against.
        settings: The eval settings. Its ``cost_budget_per_run`` caps
            the suite budget's ``max_usd``.
    """

    def __init__(
        self,
        storage: EvalStorage,
        model_backend: Model,
        settings: EvalSettings | None = None,
    ) -> None:
        self._storage = storage
        self._model_backend = model_backend
        self._settings = settings
        self.last_report: EvaluationReport[Any, Any, Any] | None = None

    async def run_suite(self, suite: EvalSuite) -> EvalRunResult:
        """Run a suite end to end and record every result.

        Args:
            suite: The suite to run.

        Returns:
            The run's outcome. The run is persisted before this returns.

        Raises:
            EvalEngineError: If the run cannot be completed.
        """
        started = time.perf_counter()
        self.last_report = None
        with _tracer.start_as_current_span("eval.run_suite") as span:
            outcome = await self._run_suite_inner(suite, started, span)
            self._annotate_span(span, suite, outcome)
            return outcome.result

    async def _run_suite_inner(
        self,
        suite: EvalSuite,
        started: float,
        span: trace.Span,
    ) -> _RunOutcome:
        """Run every case of the suite, then finalize the run."""
        self._require_price(suite)
        run_id = uuid7().hex
        await self._storage.start_run(self._run_record(run_id, suite))

        outcome = _RunOutcome(
            result=EvalRunResult(
                run_id=run_id,
                status="completed",
                finished_at=datetime.now(UTC),
                summary=self._empty_summary(),
            )
        )
        budget_cap = self._budget_cap(suite)
        try:
            evaluation = await self._evaluate(suite, budget_cap)
            self.last_report = evaluation.report
            await self._persist_report(suite, run_id, evaluation, outcome)
        except BaseException as exc:
            # BaseException, not Exception: a cancelled run (the MCP call
            # timed out, the server is stopping) raises CancelledError,
            # which is not an Exception. Without this the run row keeps
            # status="running" forever -- the stuck state _mark_run_failed
            # exists to prevent. A cancellation is recorded and re-raised
            # as itself rather than wrapped in EvalEngineError.
            #
            # The exception's text is untrusted input: it is whatever
            # the failing layer wrote, and this repo's logging pipeline
            # does not redact. So the failure is *classified* rather
            # than attached -- the house rule is `logger.exception`,
            # and it is deliberately not followed here, because
            # `logger.exception` attaches the raw message and the raw
            # traceback to the log record. The operator still gets the
            # detail: the traceback is redacted through the repo's own
            # credential redactor and logged at debug level, which the
            # INFO root leaves off by default.
            logger.error(
                "eval.run.failed run_id=%s cases=%d/%d error_type=%s",
                run_id,
                len(outcome.case_results),
                len(suite.dataset.cases),
                type(exc).__name__,
            )
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug(
                    "eval.run.failed_detail run_id=%s detail=%s",
                    run_id,
                    _redacted_traceback(exc),
                )
            await self._mark_run_failed(run_id, outcome, started)
            span.set_attribute("eval.outcome", "failed")
            span.set_attribute("eval.case_count", len(outcome.case_results))
            span.set_attribute(
                "eval.duration_ms", (time.perf_counter() - started) * 1000.0
            )
            if not isinstance(exc, Exception):
                raise
            raise EvalEngineError(
                f"the eval run {run_id!r} failed after "
                f"{len(outcome.case_results)} of "
                f"{len(suite.dataset.cases)} cases",
                details={
                    "run_id": run_id,
                    "cases_completed": len(outcome.case_results),
                    "cases_total": len(suite.dataset.cases),
                    "error_type": type(exc).__name__,
                },
            ) from exc

        outcome.result = await self._summarize_run(suite, run_id, outcome, started)
        return outcome

    async def _evaluate(
        self,
        suite: EvalSuite,
        budget_cap: float,
    ) -> _EvaluationOutcome:
        """Run the upstream pydantic-evals evaluation loop."""
        upstream = suite.dataset.to_upstream(
            evaluators=suite.evaluators,
            report_evaluators=suite.report_evaluators,
        )
        agent: Agent[None, str] = Agent(self._model_backend, output_type=str)
        model = suite.model
        spent_usd = 0.0
        budget_skipped_cases: set[str] = set()
        unidentified_budget_skips = 0
        report_names = _report_names(suite.dataset.cases)
        usage_limits = (
            UsageLimits(request_limit=suite.cost_budget.max_requests)
            if suite.cost_budget.max_requests is not None
            else None
        )

        async def task(inputs: str) -> str:
            nonlocal spent_usd, unidentified_budget_skips
            if spent_usd >= budget_cap:
                # Typed sentinel: record the skipped case's report name
                # (published by the lifecycle in this task's context), not
                # its input text — two cases may share input text, and
                # matching on text would drop a genuine failure too. An
                # unset name is not guessed at: it is counted so the run
                # fails rather than persisting the skip as a real failure.
                case_name = _current_case_name.get()
                if case_name is None:
                    unidentified_budget_skips += 1
                else:
                    budget_skipped_cases.add(case_name)
                raise _BudgetExhaustedError("the run's cost budget is exhausted")
            result = await agent.run(
                inputs,
                model_settings=ModelSettings(max_tokens=self._max_tokens(model)),
                usage_limits=usage_limits,
            )
            usage = result.usage
            tokens_in = usage.input_tokens or 0
            tokens_out = usage.output_tokens or 0
            cost = self._cost(model, tokens_in, tokens_out)
            set_eval_attribute(_ATTR_INPUT_TOKENS, tokens_in)
            set_eval_attribute(_ATTR_OUTPUT_TOKENS, tokens_out)
            set_eval_attribute(_ATTR_COST_USD, cost)
            spent_usd += cost
            return _string_output(result.output)

        # Cases run one at a time: the USD budget guard is checked before
        # each case, and a concurrent loop would make that guard racy.
        report = await upstream.evaluate(
            task,
            max_concurrency=1,
            progress=False,
            lifecycle=lambda case: _CaseIdentityLifecycle(case, report_names[id(case)]),
        )
        return _EvaluationOutcome(
            report=report,
            budget_skipped_cases=budget_skipped_cases,
            unidentified_budget_skips=unidentified_budget_skips,
        )

    async def _persist_report(
        self,
        suite: EvalSuite,
        run_id: str,
        evaluation: _EvaluationOutcome,
        outcome: _RunOutcome,
    ) -> None:
        """Convert the upstream report into the fleet's persisted rows."""
        if evaluation.unidentified_budget_skips:
            # The budget guard skipped cases it could not name because the
            # case lifecycle did not publish a report name. Failing the run
            # is the only honest outcome: persisting the skip as a real
            # failure would misreport it, and dropping it silently would
            # report a skipped case as completed.
            raise EvalEngineError(
                "the budget guard skipped "
                f"{evaluation.unidentified_budget_skips} case(s) without a "
                "published report name; the run cannot account for the skip",
                details={
                    "unidentified_skips": evaluation.unidentified_budget_skips,
                },
            )
        report = evaluation.report
        skipped_cases = set(evaluation.budget_skipped_cases)
        cases_by_name = {case.name: case for case in report.cases}
        failures_by_name = {failure.name: failure for failure in report.failures}
        report_names = _report_names(suite.dataset.cases)
        for index, case in enumerate(suite.dataset.cases):
            name = report_names[id(case)]
            if name in failures_by_name:
                await self._persist_failure(
                    run_id,
                    index,
                    name,
                    failures_by_name[name],
                    outcome,
                    skipped_cases,
                )
                continue
            report_case = cases_by_name.get(name)
            if report_case is None:
                # A case in neither report.cases nor report.failures means
                # the report's naming no longer matches the dataset's.
                # Silently skipping it would report a run with missing rows
                # as "completed"; name the case and fail the run instead.
                raise EvalEngineError(
                    f"the evaluation report has no result for case {name!r}",
                    details={
                        "case_id": name,
                        "case_index": index,
                        "report_cases": len(report.cases),
                        "report_failures": len(report.failures),
                    },
                )
            await self._persist_case(run_id, index, report_case, outcome)
        if skipped_cases:
            raise EvalEngineError(
                "the budget guard skipped case(s) that are missing from the report",
                details={"cases": sorted(skipped_cases)},
            )

    async def _persist_failure(
        self,
        run_id: str,
        index: int,
        name: str,
        failure: ReportCaseFailure,
        outcome: _RunOutcome,
        skipped_cases: set[str],
    ) -> None:
        """Persist one failed case; drop it when the budget guard skipped it."""
        if failure.name in skipped_cases:
            skipped_cases.discard(failure.name)
            outcome.budget_skipped = True
            return
        error = _redact(failure.error_message)
        logger.error(
            "eval.case.failed case_id=%s",
            name,
        )
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "eval.case.failed_detail case_id=%s detail=%s",
                name,
                _redact(failure.error_stacktrace or ""),
            )
        record = CaseRecord(
            id=uuid7().hex,
            run_id=run_id,
            case_id=name,
            case_index=index,
            actual="",
            error=error,
            scored=False,
        )
        await self._storage.add_case_result(record)
        outcome.case_results.append(record)

    async def _persist_case(
        self,
        run_id: str,
        index: int,
        case: ReportCase[str, str, dict[str, Any]],
        outcome: _RunOutcome,
    ) -> None:
        """Persist one scored (or evaluator-failed) case."""
        record = CaseRecord(
            id=uuid7().hex,
            run_id=run_id,
            case_id=case.name,
            case_index=index,
            actual=_string_output(case.output),
            scored=False,
        )
        scores = self._scores_for(record, case)
        record.scored = bool(scores)
        if case.evaluator_failures:
            failure = case.evaluator_failures[0]
            record.error = _redact(failure.error_message)
            logger.error(
                "eval.scorer.error scorer=%s case_id=%s error_type=%s",
                failure.name,
                case.name,
                failure.error_type,
            )
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug(
                    "eval.scorer.error_detail scorer=%s case_id=%s detail=%s",
                    failure.name,
                    case.name,
                    _redact(failure.error_stacktrace or ""),
                )
        await self._storage.add_case_result(record, scores)
        outcome.case_results.append(record)
        outcome.scores.extend(scores)
        self._accumulate_usage(case, outcome)

    def _scores_for(
        self,
        record: CaseRecord,
        case: ReportCase[str, str, dict[str, Any]],
    ) -> list[ScoreRecord]:
        """Convert upstream assertions and scores into ``ScoreRecord`` rows."""
        scores: list[ScoreRecord] = []
        for key, result in case.assertions.items():
            scores.append(
                ScoreRecord(
                    id=uuid7().hex,
                    case_id=record.id,
                    scorer_name=result.name or key,
                    value=1.0 if result.value else 0.0,
                    kind=_kind_for(result.name or key),
                    reasoning=result.reason,
                )
            )
        for key, result in case.scores.items():
            value = result.value
            if isinstance(value, bool):
                numeric = 1.0 if value else 0.0
            elif isinstance(value, int | float):
                numeric = float(value)
            else:
                scorer_name = result.name or key
                raise EvalEngineError(
                    f"the evaluator {scorer_name!r} returned a non-numeric "
                    f"score of type {type(value).__name__}",
                    details={
                        "scorer": scorer_name,
                        "value_type": type(value).__name__,
                    },
                )
            scores.append(
                ScoreRecord(
                    id=uuid7().hex,
                    case_id=record.id,
                    scorer_name=result.name or key,
                    value=numeric,
                    kind=_kind_for(result.name or key),
                    reasoning=result.reason,
                )
            )
        return scores

    @staticmethod
    def _accumulate_usage(
        case: ReportCase[str, str, dict[str, Any]],
        outcome: _RunOutcome,
    ) -> None:
        """Add one case's recorded token and cost attributes to the run."""
        outcome.input_tokens += int(case.attributes.get(_ATTR_INPUT_TOKENS, 0))
        outcome.output_tokens += int(case.attributes.get(_ATTR_OUTPUT_TOKENS, 0))
        outcome.spent_usd += float(case.attributes.get(_ATTR_COST_USD, 0.0))

    async def _summarize_run(
        self,
        suite: EvalSuite,
        run_id: str,
        outcome: _RunOutcome,
        started: float,
    ) -> EvalRunResult:
        """Build the run's summary, persist it, and return the outcome."""
        status = self._run_status(suite, outcome)
        summary = self._build_summary(outcome, started)
        finished_at = datetime.now(UTC)
        await self._storage.finish_run(run_id, status, finished_at, summary)
        return EvalRunResult(
            run_id=run_id,
            status=status,
            finished_at=finished_at,
            summary=summary,
        )

    def _run_status(
        self,
        suite: EvalSuite,
        outcome: _RunOutcome,
    ) -> Literal["completed", "budget_exceeded", "failed"]:
        """Return the terminal status of a run whose loop finished.

        The run is ``budget_exceeded`` when any of these holds:

        - it spent past the cap;
        - the budget guard skipped at least one case (even if spend landed
          exactly on the cap);
        - every case was skipped, so nothing was persisted.

        A run is ``failed`` when every persisted case errored -- the loop
        finished, but nothing in the run succeeded. A run with at least one
        non-errored case is ``completed``.
        """
        if outcome.spent_usd > self._budget_cap(suite):
            return "budget_exceeded"
        if outcome.budget_skipped:
            return "budget_exceeded"
        if suite.dataset.cases and not outcome.case_results:
            return "budget_exceeded"
        if outcome.case_results and all(
            record.error is not None for record in outcome.case_results
        ):
            return "failed"
        return "completed"

    def _require_price(self, suite: EvalSuite) -> None:
        """Refuse an unpriced paid model: its spend would be uncapped.

        The check is against the model that is actually called (the
        injected backend's ``model_name``), not the suite's declared
        ``model.name``: a suite can declare ``mahavishnu.mock`` while an
        engine was handed a real backend, and trusting the label would
        let a paid backend run uncapped.

        The mock backend is free. Any other backend needs a token price, or
        ``_cost`` returns 0.0, ``spent_usd`` never grows, and the operator's
        budget cap never fires.

        Raises:
            EvalEngineError: If a non-mock model has no pricing configured.
        """
        actual_model = getattr(self._model_backend, "model_name", None)
        if actual_model == MOCK_BACKEND_NAME:
            return
        if (
            suite.model.input_cost_per_1k_tokens <= 0.0
            and suite.model.output_cost_per_1k_tokens <= 0.0
        ):
            label = actual_model or type(self._model_backend).__name__
            raise EvalEngineError(
                f"the model backend {label!r} has no token price; set "
                "eval.model_input_cost_per_1k_tokens and "
                "eval.model_output_cost_per_1k_tokens "
                "(MAHAVISHNU_EVAL__MODEL_INPUT_COST_PER_1K_TOKENS / "
                "MAHAVISHNU_EVAL__MODEL_OUTPUT_COST_PER_1K_TOKENS) so "
                "cost_budget_per_run can enforce a cap",
                details={
                    "model": label,
                    "declared_model": suite.model.name,
                    "input_cost_per_1k_tokens": suite.model.input_cost_per_1k_tokens,
                    "output_cost_per_1k_tokens": suite.model.output_cost_per_1k_tokens,
                    "settings_fields": [
                        "model_input_cost_per_1k_tokens",
                        "model_output_cost_per_1k_tokens",
                    ],
                },
            )

    def _build_summary(self, outcome: _RunOutcome, started: float) -> EvalSummary:
        """Build the aggregate statistics of a run."""
        values = [score.value for score in outcome.scores]
        return EvalSummary(
            total_cases=len(outcome.case_results),
            scored_cases=sum(1 for record in outcome.case_results if record.scored),
            errors=sum(
                1 for record in outcome.case_results if record.error is not None
            ),
            duration_seconds=time.perf_counter() - started,
            cost_usd=outcome.spent_usd,
            mean_score=(sum(values) / len(values)) if values else None,
            min_score=min(values) if values else None,
            max_score=max(values) if values else None,
        )

    async def _mark_run_failed(
        self,
        run_id: str,
        outcome: _RunOutcome,
        started: float,
    ) -> None:
        """Mark a run as failed after an unhandled error.

        Without this the run row keeps ``status="running"`` and a NULL
        ``finished_at``, which reads as "still running" forever. The
        storage may be the very thing that failed, so a failure to
        record the failure is logged rather than raised -- the original
        error is the one worth surfacing.
        """
        try:
            await self._storage.finish_run(
                run_id,
                status="failed",
                finished_at=datetime.now(UTC),
                summary=self._build_summary(outcome, started),
            )
        except _PLUGIN_ERRORS as exc:  # storage failure — log, keep original error
            logger.error(
                "eval.run.record_failed run_id=%s error_type=%s",
                run_id,
                type(exc).__name__,
            )
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug(
                    "eval.run.record_failed_detail run_id=%s detail=%s",
                    run_id,
                    _redacted_traceback(exc),
                )

    def _run_record(self, run_id: str, suite: EvalSuite) -> RunRecord:
        """Build the run's record."""
        return RunRecord(
            id=run_id,
            suite_name=suite.name,
            suite_version=suite.version,
            suite_hash=suite.dataset.content_hash,
            model_configs={suite.model.name: suite.model.model_dump()},
            started_at=datetime.now(UTC),
        )

    def _annotate_span(
        self, span: trace.Span, suite: EvalSuite, outcome: _RunOutcome
    ) -> None:
        """Set the span's attributes — the closed keyspace and nothing else."""
        span.set_attribute("eval.suite_name", suite.name)
        span.set_attribute("eval.model", suite.model.name)
        span.set_attribute("eval.case_count", outcome.result.summary["total_cases"])
        span.set_attribute("eval.cost_usd", outcome.result.summary["cost_usd"])
        span.set_attribute(
            "eval.duration_ms", outcome.result.summary["duration_seconds"] * 1000.0
        )
        span.set_attribute("eval.outcome", outcome.result.status)
        span.set_attribute("eval.total_input_tokens", outcome.input_tokens)
        span.set_attribute("eval.total_output_tokens", outcome.output_tokens)

    def _budget_cap(self, suite: EvalSuite) -> float:
        """Return the effective cost cap for a suite.

        The suite's own cap is a *request*; the operator's setting is a
        *ceiling*. A caller that names a larger cap -- an MCP client
        passing ``params={"budget_usd": 1000}``, say -- is clamped down
        to it.

        Args:
            suite: The suite being run.

        Returns:
            The cap the run is held to.
        """
        cap = suite.cost_budget.max_usd
        if self._settings is not None:
            cap = min(cap, self._settings.cost_budget_per_run)
        return cap

    def _max_tokens(self, model: ModelConfig) -> int:
        """Return the effective per-call output cap for a suite.

        The suite's ``max_tokens`` is a *request*; the operator's
        ``max_tokens_per_call`` is a *ceiling*. The clamp lives here, at
        the engine, so every surface -- the CLI, the MCP tools, the eval
        pool, a direct caller -- is held to the ceiling, not only the
        surfaces that remember to clamp before building the suite.

        Args:
            model: The suite's model configuration.

        Returns:
            The token ceiling the model call is made with.
        """
        tokens = model.max_tokens
        if self._settings is not None:
            tokens = min(tokens, self._settings.max_tokens_per_call)
        return max(1, tokens)

    @staticmethod
    def _cost(model: ModelConfig, tokens_in: int, tokens_out: int) -> float:
        """Estimate the cost of one model call."""
        return (
            tokens_in / 1000.0 * model.input_cost_per_1k_tokens
            + tokens_out / 1000.0 * model.output_cost_per_1k_tokens
        )

    @staticmethod
    def _empty_summary() -> EvalSummary:
        """The summary of a run that has produced nothing yet."""
        return EvalSummary(
            total_cases=0,
            scored_cases=0,
            errors=0,
            duration_seconds=0.0,
            cost_usd=0.0,
            mean_score=None,
            min_score=None,
            max_score=None,
        )


__all__ = [
    "DEFAULT_MAX_TOKENS",
    "SPAN_ATTRIBUTE_KEYS",
    "CostBudget",
    "EvalEngine",
    "EvalEngineError",
    "EvalRunResult",
    "EvalSuite",
    "ModelConfig",
]
