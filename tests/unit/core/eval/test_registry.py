"""Direct-construction contracts for the eval surface (REQ-EVAL-001).

Phase F removed all four ``mahavishnu.eval.*`` entry-point groups: the
evaluation surface is built directly on pydantic-evals and pydantic-ai. These
tests pin that:

- no ``mahavishnu.eval.*`` entry-point group remains in ``pyproject.toml``;
- the evaluator, model-backend and storage builders answer direct calls;
- an unknown name raises the typed error naming the available options.
"""

from __future__ import annotations

from pathlib import Path
import tomllib

import pytest

from mahavishnu.core.errors import EvalEngineError, EvalScoringError, EvalStorageError
from mahavishnu.core.eval.engine import ModelConfig
from mahavishnu.core.eval.evaluators import available_evaluators, build_evaluator
from mahavishnu.core.eval.model_backends import (
    available_model_backends,
    build_model_backend,
)
from mahavishnu.core.eval.report_evaluators import (
    available_report_evaluators,
    build_report_evaluator,
)
from mahavishnu.core.eval.storage_backends import (
    SqliteEvalStorage,
    build_storage,
)

REPO_ROOT = Path(__file__).resolve().parents[4]


@pytest.mark.req(["REQ-EVAL-001"])
def test_pyproject_declares_no_eval_entry_point_groups() -> None:
    """The four dead ``mahavishnu.eval.*`` groups are gone."""
    pyproject = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())
    groups = pyproject["project"]["entry-points"].keys()
    assert not [group for group in groups if group.startswith("mahavishnu.eval.")]


@pytest.mark.req(["REQ-EVAL-001"])
def test_build_evaluator_answers_every_published_name() -> None:
    """Every published evaluator name builds an object."""
    for name in available_evaluators():
        assert build_evaluator(name) is not None


@pytest.mark.req(["REQ-EVAL-001"])
def test_build_evaluator_rejects_an_unknown_name() -> None:
    """An unknown evaluator name names the alternatives."""
    with pytest.raises(EvalScoringError, match="unknown scorer"):
        build_evaluator("nope")


@pytest.mark.req(["REQ-EVAL-002"])
def test_llm_judge_is_not_published_until_a_judge_model_is_configurable() -> None:
    """``mahavishnu.llm_judge`` is gated out of the published set.

    No eval setting supplies a judge model, so a name-built ``LLMJudge``
    would resolve against no provider and its spend would run outside
    ``cost_budget_per_run``. It builds only with an explicit ``model``.
    """
    from pydantic_evals.evaluators import LLMJudge

    from mahavishnu.core.eval.model_backends import build_mock_model

    assert "mahavishnu.llm_judge" not in available_evaluators()
    with pytest.raises(EvalScoringError, match="not available"):
        build_evaluator("mahavishnu.llm_judge")

    evaluator = build_evaluator("mahavishnu.llm_judge", model=build_mock_model())
    assert isinstance(evaluator, LLMJudge)
    assert evaluator.rubric
    assert evaluator.assertion == {
        "evaluation_name": "mahavishnu.llm_judge",
        "include_reason": True,
    }


@pytest.mark.req(["REQ-EVAL-002"])
def test_the_llm_judge_evaluator_runs_against_a_model() -> None:
    """The judge-backed evaluator evaluates a case through its model."""
    from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
    from pydantic_ai.models.function import AgentInfo, FunctionModel
    from pydantic_evals import Case, Dataset

    def _grading(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del messages
        tool = info.output_tools[0]
        return ModelResponse(
            parts=[
                ToolCallPart(
                    tool.name,
                    {"pass": True, "reason": "matches", "score": 1.0},
                )
            ]
        )

    evaluator = build_evaluator(
        "mahavishnu.llm_judge",
        model=FunctionModel(_grading, model_name="judge"),
    )
    dataset = Dataset(
        name="judge",
        cases=[Case(name="c1", inputs="q", expected_output="a")],
        evaluators=[evaluator],
    )
    report = dataset.evaluate_sync(lambda _inputs: "a")

    result = report.cases[0].assertions["mahavishnu.llm_judge"]
    assert result.value is True
    assert result.reason == "matches"


@pytest.mark.req(["REQ-EVAL-001"])
def test_build_model_backend_answers_every_published_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every published model backend builds a pydantic-ai model."""
    # The openai-compatible backend requires its credential; without it
    # the builder raises the typed EvalEngineError pinned below.
    monkeypatch.setenv("MINIMAX_API_KEY", "test-key")
    for name in available_model_backends():
        assert build_model_backend(name, ModelConfig()) is not None


@pytest.mark.req(["REQ-EVAL-002"])
def test_openai_compatible_backend_requires_an_api_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing MINIMAX_API_KEY is a typed engine error, not an internal one."""
    monkeypatch.delenv("MINIMAX_API_KEY", raising=False)
    with pytest.raises(EvalEngineError, match="MINIMAX_API_KEY") as excinfo:
        build_model_backend("mahavishnu.openai_compatible", ModelConfig())
    assert excinfo.value.details["env_var"] == "MINIMAX_API_KEY"


@pytest.mark.req(["REQ-EVAL-001"])
def test_build_model_backend_rejects_an_unknown_name() -> None:
    """An unknown backend name names the alternatives."""
    with pytest.raises(EvalEngineError, match="unknown model backend"):
        build_model_backend("DeepSeek-Flash", ModelConfig())


@pytest.mark.req(["REQ-EVAL-002"])
def test_build_report_evaluator_answers_every_published_name() -> None:
    """Every published report-level evaluator builds an object."""
    from pydantic_evals.evaluators import ReportEvaluator

    for name in available_report_evaluators():
        assert isinstance(build_report_evaluator(name), ReportEvaluator)


@pytest.mark.req(["REQ-EVAL-002"])
def test_build_report_evaluator_rejects_an_unknown_name() -> None:
    """An unknown report-evaluator name names the alternatives."""
    with pytest.raises(EvalEngineError, match="unknown report evaluator") as excinfo:
        build_report_evaluator("nope")
    assert excinfo.value.details["available"] == list(available_report_evaluators())


@pytest.mark.req(["REQ-EVAL-001"])
def test_sqlite_storage_is_obtained_by_direct_construction(
    tmp_path: Path,
) -> None:
    """``SqliteEvalStorage`` is built directly, with no entry point."""
    storage = build_storage("mahavishnu.sqlite", str(tmp_path / "runs.sqlite"))
    assert isinstance(storage, SqliteEvalStorage)
    with pytest.raises(EvalStorageError, match="unknown storage backend"):
        build_storage("nope", str(tmp_path / "runs.sqlite"))


@pytest.mark.req(["REQ-EVAL-001"])
def test_package_reexports_resolve_lazily() -> None:
    """``mahavishnu.core.eval`` exposes the public names via lazy import."""
    from mahavishnu.core import eval as eval_package

    assert callable(eval_package.build_evaluator)
    assert eval_package.SqliteEvalStorage is SqliteEvalStorage
    with pytest.raises(AttributeError):
        _ = eval_package.no_such_attribute
