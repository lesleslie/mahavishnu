"""Mock eval model (REQ-EVAL-002).

Replaces the fleet's ``MockModelBackend`` with pydantic-ai's
:class:`FunctionModel`. The function echoes the prompt back as the model's
output, which is what lets an exact-match evaluator score ``1.0`` whenever a
case's expected output equals its input — so the whole pipeline runs without
a provider credential or a network call.
"""

from __future__ import annotations

from typing import Any

from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

MOCK_BACKEND_NAME = "mahavishnu.mock"


def _prompt_text(messages: list[ModelMessage]) -> str:
    """Return the text of the most recent user prompt in ``messages``."""
    for message in reversed(messages):
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, UserPromptPart):
                    return _content_to_text(part.content)
    return ""


def _content_to_text(content: Any) -> str:
    """Flatten a user-prompt content value to plain text."""
    if isinstance(content, str):
        return content
    return "".join(str(item) for item in content)


def _echo(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Echo the prompt back and report a rough token count."""
    del info
    text = _prompt_text(messages)
    tokens = len(text) // 4
    return ModelResponse(
        parts=[TextPart(content=text)],
        usage=RequestUsage(input_tokens=tokens, output_tokens=tokens),
        model_name=MOCK_BACKEND_NAME,
    )


def build_mock_model() -> FunctionModel:
    """Return a pydantic-ai ``FunctionModel`` that echoes the prompt back."""
    return FunctionModel(_echo, model_name=MOCK_BACKEND_NAME)


__all__ = ["MOCK_BACKEND_NAME", "build_mock_model"]
