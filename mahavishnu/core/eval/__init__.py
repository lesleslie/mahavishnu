"""Model-evaluation extension points for Mahavishnu.

Phase F replaced the fleet's hand-rolled evaluation machinery with
``pydantic-evals``: cases are upstream ``Case`` objects, evaluators are
upstream ``Evaluator`` instances built through
:func:`~mahavishnu.core.eval.evaluators.build_evaluator`, and model backends
are pydantic-ai models built through
:func:`~mahavishnu.core.eval.model_backends.build_model_backend`. The four
``mahavishnu.eval.*`` entry-point groups were removed — the SQLite run store
is obtained by direct construction:
``SqliteEvalStorage(db_path=settings.db_path)``.

Public names are lazily imported so that importing ``mahavishnu.core.eval``
does not pull in oneiric, pydantic-ai, or the storage layer.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pydantic_evals import Case

    from .dataset import Dataset
    from .engine import (
        CostBudget,
        EvalEngine,
        EvalRunResult,
        EvalSuite,
        ModelConfig,
    )
    from .evaluators import (
        ContainsExpected,
        available_evaluators,
        build_evaluator,
        build_evaluators,
    )
    from .loaders import JsonlDatasetLoader
    from .model_backends import (
        OpenAICompatibleEvalModel,
        available_model_backends,
        build_mock_model,
        build_model_backend,
        build_openai_compatible_model,
    )
    from .report_evaluators import (
        available_report_evaluators,
        build_report_evaluator,
        build_report_evaluators,
    )
    from .storage_backends import SqliteEvalStorage, build_storage

__all__ = [
    "Case",
    "ContainsExpected",
    "CostBudget",
    "Dataset",
    "EvalEngine",
    "EvalRunResult",
    "EvalSuite",
    "JsonlDatasetLoader",
    "ModelConfig",
    "OpenAICompatibleEvalModel",
    "SqliteEvalStorage",
    "available_evaluators",
    "available_model_backends",
    "available_report_evaluators",
    "build_evaluator",
    "build_evaluators",
    "build_mock_model",
    "build_model_backend",
    "build_openai_compatible_model",
    "build_report_evaluator",
    "build_report_evaluators",
    "build_storage",
]

_LAZY_IMPORTS = {
    "Case": ("pydantic_evals", "Case"),
    "ContainsExpected": (".evaluators", "ContainsExpected"),
    "CostBudget": (".engine", "CostBudget"),
    "Dataset": (".dataset", "Dataset"),
    "EvalEngine": (".engine", "EvalEngine"),
    "EvalRunResult": (".engine", "EvalRunResult"),
    "EvalSuite": (".engine", "EvalSuite"),
    "JsonlDatasetLoader": (".loaders", "JsonlDatasetLoader"),
    "ModelConfig": (".engine", "ModelConfig"),
    "OpenAICompatibleEvalModel": (".model_backends", "OpenAICompatibleEvalModel"),
    "SqliteEvalStorage": (".storage_backends", "SqliteEvalStorage"),
    "available_evaluators": (".evaluators", "available_evaluators"),
    "available_model_backends": (".model_backends", "available_model_backends"),
    "available_report_evaluators": (
        ".report_evaluators",
        "available_report_evaluators",
    ),
    "build_evaluator": (".evaluators", "build_evaluator"),
    "build_evaluators": (".evaluators", "build_evaluators"),
    "build_mock_model": (".model_backends", "build_mock_model"),
    "build_model_backend": (".model_backends", "build_model_backend"),
    "build_openai_compatible_model": (
        ".model_backends",
        "build_openai_compatible_model",
    ),
    "build_report_evaluator": (".report_evaluators", "build_report_evaluator"),
    "build_report_evaluators": (".report_evaluators", "build_report_evaluators"),
    "build_storage": (".storage_backends", "build_storage"),
}


def __getattr__(name: str):
    """Lazily resolve a public name to its implementation module."""
    if entry := _LAZY_IMPORTS.get(name):
        from importlib import import_module

        module = (
            import_module(entry[0], __name__)
            if entry[0].startswith(".")
            else (import_module(entry[0]))
        )
        return getattr(module, entry[1])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
