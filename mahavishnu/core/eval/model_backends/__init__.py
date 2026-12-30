"""Direct model-backend construction for the eval framework (REQ-EVAL-002).

The four ``mahavishnu.eval.*`` entry-point groups are gone; model backends
are built directly from a published name. A backend is a pydantic-ai
:class:`~pydantic_ai.models.Model`:

* ``mahavishnu.mock`` — a ``FunctionModel`` that echoes the prompt back;
* ``mahavishnu.openai_compatible`` — a ``WrapperModel`` over an
  ``OpenAICompatibleProvider`` (MiniMax).

This module deliberately imports no pydantic-ai or pydantic-evals modules at
module scope: ``mahavishnu.pools`` imports the eval pool at package init, and
pydantic-ai lives only in the optional ``ai`` group.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mahavishnu.core.errors import EvalEngineError

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic_ai.models import Model

    from mahavishnu.core.eval.engine import ModelConfig

MOCK_BACKEND_NAME = "mahavishnu.mock"
OPENAI_COMPATIBLE_BACKEND_NAME = "mahavishnu.openai_compatible"

#: Published backend names, in stable order.
MODEL_BACKEND_NAMES: tuple[str, ...] = (
    MOCK_BACKEND_NAME,
    OPENAI_COMPATIBLE_BACKEND_NAME,
)


def available_model_backends() -> list[str]:
    """Return the model-backend names :func:`build_model_backend` accepts."""
    return list(MODEL_BACKEND_NAMES)


def build_model_backend(name: str, model_config: ModelConfig) -> Model:
    """Build the named model backend.

    Args:
        name: The backend name (e.g. ``mahavishnu.mock``).
        model_config: The suite's model configuration.

    Returns:
        The pydantic-ai model.

    Raises:
        EvalEngineError: If the name is not a published backend.
    """
    builders: dict[str, Callable[[Any], Model]] = {
        MOCK_BACKEND_NAME: _build_mock,
        OPENAI_COMPATIBLE_BACKEND_NAME: _build_openai_compatible,
    }
    builder = builders.get(name)
    if builder is None:
        available = ", ".join(MODEL_BACKEND_NAMES)
        raise EvalEngineError(
            f"unknown model backend {name!r}; available: {available}",
            details={
                "kind": "model backend",
                "name": name,
                "available": list(MODEL_BACKEND_NAMES),
            },
        )
    return builder(model_config)


def _build_mock(_config: Any) -> Model:
    """Build the mock backend, importing pydantic-ai on demand."""
    from .mock import build_mock_model

    return build_mock_model()


def _build_openai_compatible(config: Any) -> Model:
    """Build the OpenAI-compatible backend, importing pydantic-ai on demand."""
    from .openai_compatible import build_openai_compatible_model

    return build_openai_compatible_model(config.model_id, config.base_url)


def __getattr__(name: str):
    """Lazily resolve the model-backend classes and builders."""
    if name == "OpenAICompatibleEvalModel":
        from .openai_compatible import OpenAICompatibleEvalModel

        return OpenAICompatibleEvalModel
    if name == "build_mock_model":
        from .mock import build_mock_model

        return build_mock_model
    if name == "build_openai_compatible_model":
        from .openai_compatible import build_openai_compatible_model

        return build_openai_compatible_model
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "MOCK_BACKEND_NAME",
    "MODEL_BACKEND_NAMES",
    "OPENAI_COMPATIBLE_BACKEND_NAME",
    "OpenAICompatibleEvalModel",
    "available_model_backends",
    "build_mock_model",
    "build_model_backend",
    "build_openai_compatible_model",
]
