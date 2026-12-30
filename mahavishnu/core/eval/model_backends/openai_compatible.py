"""OpenAI-compatible eval model adapter (REQ-EVAL-002).

Replaces the fleet's hand-rolled ``ModelBackend`` protocol with a pydantic-ai
:class:`WrapperModel` over an :class:`OpenAICompatibleProvider`. MiniMax has
no first-class pydantic-ai provider; it is an OpenAI-compatible endpoint whose
provider is named ``minimax`` so telemetry reports
``gen_ai.provider.name=minimax``.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from pydantic_ai.models.wrapper import WrapperModel

from mahavishnu.core.errors import EvalEngineError

if TYPE_CHECKING:
    from pydantic_ai.models import Model

OPENAI_COMPATIBLE_BACKEND_NAME = "mahavishnu.openai_compatible"
DEFAULT_MINIMAX_BASE_URL = "https://api.minimax.io/v1"


class OpenAICompatibleEvalModel(WrapperModel):
    """A ``WrapperModel`` over an ``OpenAICompatibleProvider``.

    Args:
        model_name: The model id served by the endpoint (e.g. ``MiniMax-M4``).
        base_url: The endpoint's OpenAI-compatible base URL.
        api_key: The API key. Defaults to the ``MINIMAX_API_KEY`` env var.
        provider_name: The provider name recorded on responses.
    """

    def __init__(
        self,
        model_name: str,
        *,
        base_url: str,
        api_key: str | None = None,
        provider_name: str = "minimax",
    ) -> None:
        from pydantic_ai.models.openai import OpenAIChatModel
        from pydantic_ai.providers.openai_compatible import (
            OpenAICompatibleProvider,
        )

        provider = OpenAICompatibleProvider(
            provider_name,
            base_url=base_url,
            api_key=api_key,
        )
        super().__init__(OpenAIChatModel(model_name, provider=provider))


def build_openai_compatible_model(model_id: str, base_url: str | None = None) -> Model:
    """Build the OpenAI-compatible eval model.

    Args:
        model_id: The model id served by the endpoint.
        base_url: Optional base URL; defaults to the MiniMax endpoint.

    Returns:
        The wrapper model.

    Raises:
        EvalEngineError: If ``MINIMAX_API_KEY`` is not set in the environment.
    """
    api_key = os.getenv("MINIMAX_API_KEY")
    if not api_key:
        raise EvalEngineError(
            "the openai-compatible eval model needs MINIMAX_API_KEY in the "
            "environment; export it before selecting "
            "mahavishnu.openai_compatible",
            details={
                "kind": "model backend",
                "name": OPENAI_COMPATIBLE_BACKEND_NAME,
                "env_var": "MINIMAX_API_KEY",
            },
        )
    return OpenAICompatibleEvalModel(
        model_id,
        base_url=base_url or DEFAULT_MINIMAX_BASE_URL,
        api_key=api_key,
    )


__all__ = [
    "DEFAULT_MINIMAX_BASE_URL",
    "OPENAI_COMPATIBLE_BACKEND_NAME",
    "OpenAICompatibleEvalModel",
    "build_openai_compatible_model",
]
