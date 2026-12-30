"""Contract tests for the eval engine (REQ-EVAL-003).

Validates:

- a suite produces one case result and one score per case, and the run
  is persisted with a terminal status;
- the run result carries its id, status, finish time, and summary;
- budget arithmetic: landing exactly on the cap completes, spending past
  it is ``budget_exceeded``, and a first case that blows the budget stops
  the run before any other case runs;
- a case whose model call fails is recorded with its error and the run
  continues;
- each score references its own case result row.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime
import logging
from typing import TYPE_CHECKING, Any

import httpx
import httpx2
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage
from pydantic_evals import Case
from pydantic_evals.evaluators import Evaluator, EvaluatorContext
import pytest

from mahavishnu.core.errors import EvalEngineError, EvalStorageError
from mahavishnu.core.eval.dataset import Dataset
from mahavishnu.core.eval.engine import (
    CostBudget,
    EvalEngine,
    EvalSuite,
    ModelConfig,
)
from mahavishnu.core.eval.evaluators import build_evaluator
from mahavishnu.core.eval.model_backends import (
    available_model_backends,
    build_mock_model,
    build_model_backend,
)
from mahavishnu.core.eval.storage_backends.sqlite import SqliteEvalStorage

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from pydantic_ai.models import Model

    from mahavishnu.core.eval.storage import CaseRecord, ScoreRecord

#: At this price a five-character prompt costs exactly 2.00:
#: 1 input token + 1 output token at 1000.00 per 1000 tokens.
PRICE_PER_1K = 1000.0

#: A fake credential that the repo's credential redactor recognises
#: (it matches the ``api_key=sk-live-...`` API-key pattern). The
#: tests below assert it never reaches the eval store or the logs.
LEAKED_API_KEY = "sk-live-ABCDEFGHIJKLMNOPQRSTUVWX"


def _prompt(messages: list[ModelMessage]) -> str:
    """Return the last user prompt's text."""
    for message in reversed(messages):
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, UserPromptPart):
                    return part.content if isinstance(part.content, str) else ""
    return ""


def _echo_response(text: str) -> ModelResponse:
    """Echo ``text`` back with a rough token count."""
    tokens = len(text) // 4
    return ModelResponse(
        parts=[TextPart(content=text)],
        usage=RequestUsage(input_tokens=tokens, output_tokens=tokens),
        model_name="mahavishnu.mock",
    )


def _model_failing_on(
    fail_on: str,
    error_factory: Callable[[], Exception],
) -> FunctionModel:
    """Build a FunctionModel that raises on one prompt and echoes the rest."""

    def _fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        text = _prompt(messages)
        if text == fail_on:
            raise error_factory()
        return _echo_response(text)

    return FunctionModel(_fn, model_name="mahavishnu.mock")


def _dataset(prompts: list[str]) -> Dataset:
    """Build a dataset whose cases expect their own input."""
    return Dataset(
        name="golden",
        cases=[
            Case(
                name=f"case-{index}",
                inputs=prompt,
                expected_output=prompt,
                metadata={},
            )
            for index, prompt in enumerate(prompts)
        ],
        content_hash=f"hash-{len(prompts)}",
        version="v0",
    )


def _suite(
    prompts: list[str],
    *,
    max_usd: float = 5.0,
    price_per_1k: float = 0.0,
) -> EvalSuite:
    """Build a suite that scores each case with the exact-match evaluator."""
    return EvalSuite(
        name="golden",
        version="v0",
        dataset=_dataset(prompts),
        evaluators=[build_evaluator("mahavishnu.exact_match")],
        model=ModelConfig(
            name="mahavishnu.mock",
            input_cost_per_1k_tokens=price_per_1k,
            output_cost_per_1k_tokens=price_per_1k,
        ),
        cost_budget=CostBudget(max_usd=max_usd),
    )


@pytest.mark.req(["REQ-EVAL-003"])
async def test_suite_produces_case_and_score_records(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A two-case suite records two case results and two scores."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    result = await engine.run_suite(_suite(["hello", "world"]))
    assert result.status == "completed"

    details = await storage.get_run(result.run_id)
    assert details is not None
    assert len(details.case_results) == 2
    assert len(details.scores) == 2
    assert details.run.status == "completed"
    assert all(record.scored for record in details.case_results)


@pytest.mark.req(["REQ-EVAL-003"])
async def test_result_is_fully_populated(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """The run result carries its id, status, finish time, and summary."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    result = await engine.run_suite(_suite(["hello"]))
    assert result.run_id
    assert result.status == "completed"
    assert result.finished_at is not None
    assert result.summary["total_cases"] == 1
    assert result.summary["scored_cases"] == 1
    assert result.summary["mean_score"] == 1.0


@pytest.mark.req(["REQ-EVAL-003"])
async def test_budget_landed_on_exactly_completes(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A run that lands exactly on 100% of its budget completes."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)
    suite = _suite(["hello", "world"], max_usd=4.0, price_per_1k=PRICE_PER_1K)

    result = await engine.run_suite(suite)
    assert result.status == "completed"
    assert result.summary["cost_usd"] == pytest.approx(4.0)


@pytest.mark.req(["REQ-EVAL-003"])
async def test_spending_past_the_budget_is_flagged(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A run that spends past its budget is marked budget_exceeded."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)
    suite = _suite(["hello", "world"], max_usd=3.0, price_per_1k=PRICE_PER_1K)

    result = await engine.run_suite(suite)
    assert result.status == "budget_exceeded"
    assert result.summary["cost_usd"] == pytest.approx(4.0)


@pytest.mark.req(["REQ-EVAL-003"])
async def test_first_case_over_the_whole_budget_stops_the_run(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A first case that blows the budget means no other case runs."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)
    suite = _suite(["hello", "world"], max_usd=1.0, price_per_1k=PRICE_PER_1K)

    result = await engine.run_suite(suite)
    assert result.status == "budget_exceeded"

    details = await storage.get_run(result.run_id)
    assert details is not None
    assert len(details.case_results) == 1


@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_zero_budget_runs_no_case_and_is_not_completed(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A budget of zero executes nothing and says so.

    The caller asked for a zero budget, so the run cannot execute a
    case. Reporting that as ``completed`` would tell the caller the
    suite ran when not one case did -- and, because the MCP tool
    reports the cycle's case count to the health feed, a "successful"
    zero-case run is what a client uses to warm the feed with an
    empty entity count.
    """
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)
    suite = _suite(["hello", "world"], max_usd=0.0)

    result = await engine.run_suite(suite)

    assert result.status == "budget_exceeded"
    assert result.summary["total_cases"] == 0
    assert result.summary["cost_usd"] == 0.0

    details = await storage.get_run(result.run_id)
    assert details is not None
    assert details.run.status == "budget_exceeded"
    assert details.case_results == []


@pytest.mark.req(["REQ-EVAL-003"])
async def test_an_unhandled_failure_marks_the_run_failed(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A storage failure leaves the run ``failed``, not ``running``.

    Without this the run row keeps ``status="running"`` and a NULL
    ``finished_at`` forever, and the case results already persisted
    are orphaned under a run that looks like it is still going.
    """

    class _FailingStorage(SqliteEvalStorage):
        """A store that fails on the second case result."""

        def __init__(self, db_path: Path) -> None:
            super().__init__(db_path)
            self._seen = 0

        async def add_case_result(
            self,
            case: CaseRecord,
            scores: Sequence[ScoreRecord] = (),
        ) -> None:
            self._seen += 1
            if self._seen == 2:
                raise EvalStorageError("simulated disk failure")
            await super().add_case_result(case, scores)

    storage = _FailingStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    with pytest.raises(EvalEngineError):
        await engine.run_suite(_suite(["hello", "world", "again"]))

    runs = await storage.list_runs(limit=10)
    assert len(runs) == 1
    assert runs[0].status == "failed"
    assert runs[0].finished_at is not None


@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_failure_does_not_leak_the_cause_into_the_error(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """The raised error carries structure, not the failing layer's text.

    ``MahavishnuError.to_dict()`` serialises ``details`` into API
    responses, and an arbitrary exception's message can carry anything
    the failing layer put in it -- a connection string, a file path, a
    fragment of a credential. The cause belongs in the log; the client
    gets the run id and the counts.
    """

    class _LeakyStorage(SqliteEvalStorage):
        """A store whose failure message looks like a credential."""

        async def add_case_result(
            self,
            case: CaseRecord,
            scores: Sequence[ScoreRecord] = (),
        ) -> None:
            raise EvalStorageError("connection failed: password=hunter2 db=eval-runs")

    storage = _LeakyStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    with pytest.raises(EvalEngineError) as excinfo:
        await engine.run_suite(_suite(["hello", "world"]))

    error = excinfo.value
    assert "hunter2" not in str(error)
    assert "hunter2" not in repr(error.details)
    assert error.details["error_type"] == "EvalStorageError"
    assert error.details["run_id"]


@pytest.mark.req(["REQ-EVAL-003"])
async def test_failing_case_does_not_stop_the_run(tmp_path: Path) -> None:
    """A case whose model call fails is recorded and the run continues."""
    model = _model_failing_on("boom", lambda: RuntimeError("model exploded"))

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    result = await engine.run_suite(_suite(["hello", "boom", "world"]))
    assert result.status == "completed"

    details = await storage.get_run(result.run_id)
    assert details is not None
    assert len(details.case_results) == 3
    failed = [record for record in details.case_results if record.error]
    assert len(failed) == 1
    assert failed[0].error is not None
    assert "model exploded" in failed[0].error


@pytest.mark.req(["REQ-EVAL-003"])
@pytest.mark.parametrize(
    "error_factory",
    [
        lambda: httpx2.ConnectError("backend down"),
        lambda: httpx.ConnectError("backend down"),
        lambda: ImportError("provider SDK not installed"),
    ],
)
async def test_plugin_backend_errors_are_recorded_and_run_continues(
    tmp_path: Path, error_factory: Callable[[], Exception]
) -> None:
    """Provider HTTP/import errors are a case error, not a failed run."""
    model = _model_failing_on("boom", error_factory)

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    result = await engine.run_suite(_suite(["hello", "boom", "world"]))

    assert result.status == "completed"
    details = await storage.get_run(result.run_id)
    assert details is not None
    failed = [record for record in details.case_results if record.error]
    assert len(failed) == 1
    assert failed[0].error is not None
    assert (
        "backend down" in failed[0].error
        or "provider SDK not installed" in failed[0].error
    )


@pytest.mark.req(["REQ-EVAL-003"])
async def test_mark_run_failed_swallows_plugin_storage_error(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A plugin error from finish_run is logged; the original error surfaces."""

    class _DoubleFailingStorage(SqliteEvalStorage):
        async def add_case_result(
            self,
            case: CaseRecord,
            scores: Sequence[ScoreRecord] = (),
        ) -> None:
            raise EvalStorageError("disk failure")

        async def finish_run(self, *args: object, **kwargs: object) -> None:
            raise httpx2.ConnectError("store down")

    storage = _DoubleFailingStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    with pytest.raises(EvalEngineError) as excinfo:
        await engine.run_suite(_suite(["hello"]))

    assert excinfo.value.details["error_type"] == "EvalStorageError"


@pytest.mark.req(["REQ-EVAL-003"])
async def test_scores_reference_their_own_case_result(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """Each score's case_id is the id of its own case result row."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    result = await engine.run_suite(_suite(["hello", "world"]))
    details = await storage.get_run(result.run_id)
    assert details is not None

    case_ids = {record.id for record in details.case_results}
    assert {score.case_id for score in details.scores} <= case_ids
    assert all(
        score.scorer_name == "mahavishnu.exact_match" for score in details.scores
    )


@pytest.mark.req(["REQ-EVAL-002"])
async def test_mock_model_echoes_the_prompt() -> None:
    """The mock model echoes the prompt through a pydantic-ai Agent."""
    from pydantic_ai import Agent

    agent: Agent[None, str] = Agent(build_mock_model(), output_type=str)
    result = await agent.run("hello")
    assert result.output == "hello"
    assert result.usage.input_tokens == 1
    assert result.usage.output_tokens == 1


@pytest.mark.req(["REQ-EVAL-002"])
def test_mock_backend_is_published() -> None:
    """The mock backend is published and builds a FunctionModel."""
    assert "mahavishnu.mock" in available_model_backends()
    assert isinstance(
        build_model_backend("mahavishnu.mock", ModelConfig()), FunctionModel
    )


@pytest.mark.req(["REQ-EVAL-002"])
def test_openai_compatible_backend_is_a_wrapper_model_over_the_provider() -> None:
    """The fleet's OpenAI-compatible backend is a pydantic-ai WrapperModel."""
    from pydantic_ai.models.wrapper import WrapperModel

    from mahavishnu.core.eval.model_backends import OpenAICompatibleEvalModel

    model = OpenAICompatibleEvalModel(
        "MiniMax-M4",
        base_url="https://example.invalid/v1",
        api_key="test-key",
    )
    assert isinstance(model, WrapperModel)
    assert model.model_name == "MiniMax-M4"
    provider = getattr(model.wrapped, "provider", None)
    assert getattr(provider, "name", None) == "minimax"
    assert str(getattr(provider, "base_url", "")) == "https://example.invalid/v1/"


@pytest.mark.req(["REQ-EVAL-003"])
async def test_the_operators_budget_caps_a_larger_suite_budget(
    tmp_path: Path,
) -> None:
    """A suite that asks for a bigger budget is held to the operator's.

    The suite's ``CostBudget`` is a request; the operator's
    ``cost_budget_per_run`` is a ceiling. Without the clamp, a caller
    that names a large budget spends money nobody authorised.
    """
    from mahavishnu.core.eval.settings import EvalSettings

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    settings = EvalSettings(
        enabled=True,
        db_path=str(tmp_path / "runs.sqlite"),
        cost_budget_per_run=2.0,
    )
    engine = EvalEngine(
        storage=storage,
        model_backend=build_mock_model(),
        settings=settings,
    )
    suite = _suite(["hello", "world", "again", "more"])
    suite.cost_budget = CostBudget(max_usd=1000.0)
    suite.model = ModelConfig(
        name="mahavishnu.mock",
        input_cost_per_1k_tokens=PRICE_PER_1K,
        output_cost_per_1k_tokens=PRICE_PER_1K,
    )

    result = await engine.run_suite(suite)

    # Each case costs 2.00 at this price, so the operator's 2.00 cap
    # stops the run after the first case. Without the clamp all four
    # would run and the run would have cost 8.00.
    assert result.summary["total_cases"] == 1
    assert result.summary["cost_usd"] == pytest.approx(2.0)
    # Cases were skipped by the budget guard, so the run is
    # `budget_exceeded` even though spend landed exactly on the cap.
    assert result.status == "budget_exceeded"


# ── credential redaction on the failure paths ─────────────────────────
# The exception text is whatever the failing layer wrote. A model or
# evaluator that echoes its auth header puts a live credential in that
# text, and this repo's logging pipeline does not redact — so the
# engine's own redaction is the only thing standing between the
# credential and the eval store (and the logs).


@pytest.mark.req(["REQ-EVAL-003"])
async def test_failing_case_error_is_credential_redacted(tmp_path: Path) -> None:
    """A failing case's recorded error must not carry the credential.

    ``record.error`` is persisted by ``add_case_result`` and rendered
    in run reports, so the raw exception text would persist the key.
    """
    model = _model_failing_on(
        "hello",
        lambda: RuntimeError(f"model call failed: api_key={LEAKED_API_KEY}"),
    )

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    result = await engine.run_suite(_suite(["hello"]))
    details = await storage.get_run(result.run_id)
    assert details is not None

    failed = [record for record in details.case_results if record.error]
    assert len(failed) == 1
    failed_error = failed[0].error
    assert failed_error is not None
    assert LEAKED_API_KEY not in failed_error
    # Only the credential is redacted — the message survives, so the
    # operator still learns what went wrong.
    assert "model call failed" in failed_error


@pytest.mark.req(["REQ-EVAL-003"])
async def test_failing_case_logs_no_credential(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failing case's log output must not carry the credential."""
    model = _model_failing_on(
        "hello",
        lambda: RuntimeError(f"model call failed: api_key={LEAKED_API_KEY}"),
    )

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    with caplog.at_level(logging.DEBUG, logger="mahavishnu.core.eval.engine"):
        await engine.run_suite(_suite(["hello"]))

    assert LEAKED_API_KEY not in caplog.text


@pytest.mark.req(["REQ-EVAL-003"])
async def test_failing_scorer_error_is_credential_redacted(tmp_path: Path) -> None:
    """A failing evaluator's recorded error must not carry the credential.

    The evaluator path writes to the same ``record.error`` field as the
    model-call path, so it needs the same redaction.
    """

    @dataclass(repr=False)
    class _LeakyScorer(Evaluator[object, object, object]):
        evaluation_name: str = "leaky"

        def evaluate(self, ctx: EvaluatorContext[object, object, object]) -> Any:
            raise RuntimeError(f"scorer failed: api_key={LEAKED_API_KEY}")

    suite = EvalSuite(
        name="golden",
        version="v0",
        dataset=_dataset(["hello"]),
        evaluators=[_LeakyScorer()],
        model=ModelConfig(
            name="mahavishnu.mock",
            input_cost_per_1k_tokens=0.0,
            output_cost_per_1k_tokens=0.0,
        ),
        cost_budget=CostBudget(max_usd=5.0),
    )
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=build_mock_model())

    result = await engine.run_suite(suite)
    details = await storage.get_run(result.run_id)
    assert details is not None

    failed = [record for record in details.case_results if record.error]
    assert len(failed) == 1
    failed_error = failed[0].error
    assert failed_error is not None
    assert LEAKED_API_KEY not in failed_error
    assert "scorer failed" in failed_error


@pytest.mark.req(["REQ-EVAL-003"])
async def test_skipped_cases_mark_the_run_budget_exceeded(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A run whose budget guard skipped cases is not ``completed``.

    Six 1.0-cost cases under a 5.0 cap: the first five run (spend lands
    exactly on the cap) and the sixth is skipped. The persisted result has
    5 cases, 0 errors, and status ``budget_exceeded``.
    """
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)
    suite = _suite(
        ["hello", "world", "again", "more", "extra", "sixth"],
        max_usd=5.0,
        price_per_1k=500.0,
    )

    result = await engine.run_suite(suite)

    assert result.status == "budget_exceeded"
    assert result.summary["total_cases"] == 5
    assert result.summary["errors"] == 0
    assert result.summary["cost_usd"] == pytest.approx(5.0)


@pytest.mark.req(["REQ-EVAL-003"])
async def test_budget_sentinel_is_not_detected_by_error_text(
    tmp_path: Path,
) -> None:
    """A model error whose text looks like the sentinel is still an error.

    The budget guard uses a tracked sentinel input, not a substring match
    on upstream's error text: a genuine model failure mentioning the
    sentinel class name must be persisted as a failed case, not dropped.
    """
    model = _model_failing_on(
        "hello",
        lambda: RuntimeError("_BudgetExhaustedError: not actually the budget"),
    )
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    result = await engine.run_suite(_suite(["hello"], max_usd=5.0))

    assert result.status == "failed"
    details = await storage.get_run(result.run_id)
    assert details is not None
    assert len(details.case_results) == 1
    assert details.case_results[0].error is not None
    assert "_BudgetExhaustedError" in details.case_results[0].error


@pytest.mark.req(["REQ-EVAL-003"])
async def test_an_unpriced_non_mock_backend_is_refused(tmp_path: Path) -> None:
    """A paid backend with zero pricing cannot run uncapped.

    The suite declares the mock name, but the engine was handed a real
    backend: the check is against the model actually called, not the
    declared label.
    """
    from mahavishnu.core.eval.model_backends import OpenAICompatibleEvalModel

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    model = OpenAICompatibleEvalModel(
        "MiniMax-M4",
        base_url="https://example.invalid/v1",
        api_key="test-key",
    )
    engine = EvalEngine(storage=storage, model_backend=model)
    suite = _suite(["hello"], max_usd=5.0)

    with pytest.raises(EvalEngineError, match="no token price") as excinfo:
        await engine.run_suite(suite)

    assert excinfo.value.details["model"] == "MiniMax-M4"
    assert "model_input_cost_per_1k_tokens" in str(excinfo.value)
    assert await storage.list_runs() == []


@pytest.mark.req(["REQ-EVAL-003"])
async def test_an_unpriced_mock_backend_is_not_refused_when_mislabeled(
    tmp_path: Path,
) -> None:
    """A mock backend is free even if the suite declares a paid label."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=build_mock_model())
    suite = _suite(["hello"], max_usd=5.0)
    suite.model = ModelConfig(name="mahavishnu.openai_compatible")

    result = await engine.run_suite(suite)

    assert result.status == "completed"
    assert result.summary["cost_usd"] == 0.0


@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_priced_non_mock_backend_accounts_for_its_spend(
    tmp_path: Path,
) -> None:
    """A priced non-mock backend is allowed and its spend is accounted."""
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=build_mock_model())
    suite = _suite(["hello"], max_usd=5.0, price_per_1k=1000.0)
    suite.model = ModelConfig(
        name="mahavishnu.openai_compatible",
        input_cost_per_1k_tokens=1000.0,
        output_cost_per_1k_tokens=1000.0,
    )

    result = await engine.run_suite(suite)

    assert result.status == "completed"
    assert result.summary["cost_usd"] == pytest.approx(2.0)


@pytest.mark.req(["REQ-EVAL-003"])
async def test_budget_skip_does_not_drop_a_failure_with_the_same_input(
    tmp_path: Path,
) -> None:
    """A genuine failure sharing input text with a skipped case survives.

    Case ``a`` fails on "shared" without spending; case ``b`` (same input)
    spends the whole budget; case ``c`` (same input) is budget-skipped.
    Matching skips by input text would drop ``a``'s genuine failure.
    """
    calls = 0

    def _fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        del info
        calls += 1
        if calls == 1:
            raise RuntimeError("model exploded")
        return _echo_response(_prompt(messages))

    model = FunctionModel(_fn, model_name="mahavishnu.mock")
    dataset = Dataset(
        name="shared-inputs",
        cases=[
            Case(name="a", inputs="shared", expected_output="shared", metadata={}),
            Case(name="b", inputs="shared", expected_output="shared", metadata={}),
            Case(name="c", inputs="shared", expected_output="shared", metadata={}),
        ],
        content_hash="hash-shared",
        version="v0",
    )
    suite = EvalSuite(
        name="shared-inputs",
        version="v0",
        dataset=dataset,
        evaluators=[build_evaluator("mahavishnu.exact_match")],
        model=ModelConfig(
            name="mahavishnu.mock",
            input_cost_per_1k_tokens=PRICE_PER_1K,
            output_cost_per_1k_tokens=PRICE_PER_1K,
        ),
        cost_budget=CostBudget(max_usd=2.0),
    )
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    result = await engine.run_suite(suite)

    assert result.status == "budget_exceeded"
    details = await storage.get_run(result.run_id)
    assert details is not None
    by_case = {record.case_id: record for record in details.case_results}
    assert set(by_case) == {"a", "b"}
    assert by_case["a"].error is not None
    assert "model exploded" in by_case["a"].error
    assert by_case["b"].error is None


@pytest.mark.req(["REQ-EVAL-003"])
async def test_every_case_erroring_marks_the_run_failed(tmp_path: Path) -> None:
    """A run whose every case errored is ``failed``, not ``completed``."""
    model = _model_failing_on("boom", lambda: RuntimeError("model exploded"))
    dataset = Dataset(
        name="all-fail",
        cases=[
            Case(name="a", inputs="boom", expected_output="boom", metadata={}),
            Case(name="b", inputs="boom", expected_output="boom", metadata={}),
        ],
        content_hash="hash-fail",
        version="v0",
    )
    suite = EvalSuite(
        name="all-fail",
        version="v0",
        dataset=dataset,
        evaluators=[build_evaluator("mahavishnu.exact_match")],
        model=ModelConfig(name="mahavishnu.mock"),
    )
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    result = await engine.run_suite(suite)

    assert result.status == "failed"
    assert result.summary["total_cases"] == 2
    assert result.summary["errors"] == 2
    details = await storage.get_run(result.run_id)
    assert details is not None
    assert details.run.status == "failed"


@pytest.mark.req(["REQ-EVAL-003"])
async def test_an_unnamed_case_is_persisted_under_its_report_name(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """An unnamed case maps to upstream's ``Case <n>`` report name."""
    dataset = Dataset(
        name="unnamed",
        cases=[Case(inputs="hello", expected_output="hello", metadata={})],
        content_hash="hash-unnamed",
        version="v0",
    )
    suite = EvalSuite(
        name="unnamed",
        version="v0",
        dataset=dataset,
        evaluators=[build_evaluator("mahavishnu.exact_match")],
        model=ModelConfig(name="mahavishnu.mock"),
    )
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    result = await engine.run_suite(suite)

    assert result.status == "completed"
    details = await storage.get_run(result.run_id)
    assert details is not None
    assert [record.case_id for record in details.case_results] == ["Case 1"]


@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_report_missing_a_case_is_not_silently_completed(
    tmp_path: Path,
) -> None:
    """A case in neither report.cases nor report.failures fails the run.

    Silently dropping such a case would persist no row yet report the run
    as completed; the persist pass raises and names the case instead.
    """
    from pydantic_evals.reporting import EvaluationReport

    from mahavishnu.core.eval.engine import (
        EvalRunResult,
        _EvaluationOutcome,
        _RunOutcome,
    )

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=build_mock_model())
    suite = _suite(["hello"])
    outcome = _RunOutcome(
        result=EvalRunResult(
            run_id="run-1",
            status="completed",
            finished_at=datetime.now(UTC),
            summary=engine._empty_summary(),
        )
    )
    evaluation = _EvaluationOutcome(
        report=EvaluationReport(name="golden", cases=[], failures=[])
    )

    with pytest.raises(EvalEngineError, match="no result for case") as excinfo:
        await engine._persist_report(suite, "run-1", evaluation, outcome)

    assert excinfo.value.details["case_id"] == "case-0"


@pytest.mark.req(["REQ-EVAL-003"])
async def test_an_unidentified_budget_skip_fails_the_run(
    tmp_path: Path,
    mock_model_backend: Model,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A budget skip with no published case name fails the run.

    The skip is tracked by the report name the case lifecycle publishes.
    If that name is unset the skip cannot be matched to a failure: dropping
    it or persisting it as a real failure would both misreport the run, so
    the run is marked failed.
    """
    from mahavishnu.core.eval import engine as engine_module

    async def _no_setup(self: Any) -> None:
        del self

    monkeypatch.setattr(engine_module._CaseIdentityLifecycle, "setup", _no_setup)
    engine_module._current_case_name.set(None)

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)
    suite = _suite(["hello", "world"], max_usd=0.0)

    with pytest.raises(EvalEngineError, match="failed after"):
        await engine.run_suite(suite)

    runs = await storage.list_runs()
    assert len(runs) == 1
    assert runs[0].status == "failed"


@pytest.mark.req(["REQ-EVAL-003"])
def test_report_evaluators_are_opt_in() -> None:
    """A suite gets no report-level evaluator by default.

    A confusion matrix over open-ended text turns every distinct answer
    into its own class and renders a vacuous k × k table in every report.
    """
    assert _suite(["hello"]).report_evaluators == []


@pytest.mark.req(["REQ-EVAL-009"])
async def test_an_opted_in_report_evaluator_populates_analyses(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """An opted-in confusion matrix lands in the engine's report."""
    from mahavishnu.core.eval.report_evaluators import build_report_evaluator

    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)
    suite = _suite(["alpha", "beta"])
    suite.report_evaluators = [build_report_evaluator("mahavishnu.confusion_matrix")]

    result = await engine.run_suite(suite)

    assert result.status == "completed"
    report = engine.last_report
    assert report is not None
    assert [analysis.type for analysis in report.analyses] == ["confusion_matrix"]


@pytest.mark.req(["REQ-EVAL-003"])
def test_duplicate_case_names_are_refused() -> None:
    """Dataset refuses case names that collide in the upstream report."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="duplicate case name"):
        Dataset(
            name="dup",
            cases=[
                Case(name="c1", inputs="a", expected_output="a"),
                Case(name="c1", inputs="b", expected_output="b"),
            ],
            content_hash="hash-dup",
        )
    # An unnamed case reports ``Case <index>``; that can collide too.
    with pytest.raises(ValidationError, match="duplicate case name"):
        Dataset(
            name="collide",
            cases=[
                Case(name="Case 2", inputs="a", expected_output="a"),
                Case(inputs="b", expected_output="b"),
            ],
            content_hash="hash-collide",
        )


@pytest.mark.req(["REQ-EVAL-003"])
async def test_the_engine_clamps_max_tokens_to_the_operator_ceiling(
    tmp_path: Path,
) -> None:
    """The engine holds every surface to max_tokens_per_call."""
    from mahavishnu.core.eval.settings import EvalSettings

    captured: list[Any] = []

    def _fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        captured.append(info.model_settings)
        return _echo_response(_prompt(messages))

    model = FunctionModel(_fn, model_name="mahavishnu.mock")
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    settings = EvalSettings(
        enabled=True,
        db_path=str(tmp_path / "runs.sqlite"),
        max_tokens_per_call=256,
    )
    engine = EvalEngine(storage=storage, model_backend=model, settings=settings)
    suite = _suite(["hello"])
    suite.model = ModelConfig(name="mahavishnu.mock", max_tokens=1024)

    result = await engine.run_suite(suite)

    assert result.status == "completed"
    assert captured and captured[0] is not None
    assert captured[0]["max_tokens"] == 256


@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_cancelled_run_is_marked_failed(tmp_path: Path) -> None:
    """Cancellation records the run failed instead of leaving it running."""
    started = asyncio.Event()
    release = asyncio.Event()

    async def _block(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        started.set()
        await release.wait()
        return _echo_response(_prompt(messages))

    model = FunctionModel(_block, model_name="mahavishnu.mock")
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    task = asyncio.create_task(engine.run_suite(_suite(["hello"])))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    runs = await storage.list_runs()
    assert len(runs) == 1
    assert runs[0].status == "failed"
    assert runs[0].finished_at is not None


@pytest.mark.req(["REQ-EVAL-003"])
def test_model_config_and_budget_reject_out_of_range_values() -> None:
    """max_tokens must be positive and max_usd must not be negative."""
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        ModelConfig(max_tokens=0)
    with pytest.raises(ValidationError):
        ModelConfig(max_tokens=-1)
    with pytest.raises(ValidationError):
        CostBudget(max_usd=-1.0)
    assert CostBudget(max_usd=0.0).max_usd == 0.0


@pytest.mark.req(["REQ-EVAL-003"])
async def test_a_failure_with_an_empty_message_still_counts_as_an_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed case whose redacted error is '' is still a failure."""
    from mahavishnu.core.eval import engine as engine_module

    monkeypatch.setattr(engine_module, "_redact", lambda _text: "")
    model = _model_failing_on("boom", lambda: RuntimeError("model exploded"))
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=model)

    result = await engine.run_suite(_suite(["boom"]))

    assert result.status == "failed"
    assert result.summary["errors"] == 1
    details = await storage.get_run(result.run_id)
    assert details is not None
    assert len(details.case_results) == 1
    assert details.case_results[0].error == ""


@pytest.mark.req(["REQ-EVAL-002"])
async def test_an_unscored_run_reports_no_score_statistics(
    tmp_path: Path,
    mock_model_backend: Model,
) -> None:
    """A run whose cases produced no scores reports None, not zero."""
    dataset = Dataset(
        name="unscored",
        cases=[Case(name="c1", inputs="hello", metadata={})],
        content_hash="hash-unscored",
        version="v0",
    )
    suite = EvalSuite(
        name="unscored",
        version="v0",
        dataset=dataset,
        evaluators=[build_evaluator("mahavishnu.contains")],
        model=ModelConfig(name="mahavishnu.mock"),
    )
    storage = SqliteEvalStorage(tmp_path / "runs.sqlite")
    engine = EvalEngine(storage=storage, model_backend=mock_model_backend)

    result = await engine.run_suite(suite)

    assert result.status == "completed"
    assert result.summary["scored_cases"] == 0
    assert result.summary["mean_score"] is None
    assert result.summary["min_score"] is None
    assert result.summary["max_score"] is None


@pytest.mark.req(["REQ-EVAL-003"])
def test_a_non_numeric_score_is_rejected(tmp_path: Path) -> None:
    """A string score is rejected instead of coerced to 1.0.

    The old coercion mapped any truthy value to 1.0, so a string like
    "fail" scored a case as perfect. Unknown value types raise.
    """
    from pydantic_evals.evaluators import EvaluationResult, EvaluatorSpec
    from pydantic_evals.reporting import ReportCase

    from mahavishnu.core.eval.storage import CaseRecord

    engine = EvalEngine(
        storage=SqliteEvalStorage(tmp_path / "runs.sqlite"),
        model_backend=build_mock_model(),
    )
    record = CaseRecord(
        id="case-row-1",
        run_id="run-1",
        case_id="case-0",
        case_index=0,
        actual="hello",
        scored=False,
    )
    bad_score: Any = EvaluationResult(
        name="quality",
        value="fail",
        reason=None,
        source=EvaluatorSpec(name="quality", arguments=None),
    )
    report_case = ReportCase[str, str, dict[str, Any]](
        name="case-0",
        inputs="hello",
        metadata={},
        expected_output="hello",
        output="hello",
        metrics={},
        attributes={},
        scores={"quality": bad_score},
        labels={},
        assertions={},
        task_duration=0.0,
        total_duration=0.0,
    )

    with pytest.raises(EvalEngineError, match="non-numeric score") as excinfo:
        engine._scores_for(record, report_case)

    assert excinfo.value.details["value_type"] == "str"
