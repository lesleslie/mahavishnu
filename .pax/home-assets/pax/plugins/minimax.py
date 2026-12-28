"""MiniMax models for Pax, under the `minimax:` prefix.

`/model add` offers `minimax:MiniMax-M4`, `minimax:MiniMax-M3.1-Flash`, and
`minimax:DeepSeek-Flash` (MiniMax's alias for DeepSeek V4.1 Flash 1214).
Other `minimax:NAME` values can be typed. The key is read from
`MINIMAX_API_KEY` in the environment, or else from
the `/keys` entry of that name, and the endpoint from `MINIMAX_BASE_URL`
(default `https://api.minimax.io/v1`).

MiniMax has no provider of its own in Pydantic AI, so the models are built as
OpenAI-compatible chat models. The profile matters. Pydantic AI's own
`minimax_model_profile` gives the MiniMax models it lists these flags, and M4,
which that list does not cover, gets the same ones:

- Tool schemas have their `$defs` inlined. MiniMax models stringify nested tool
  arguments whose schema is a `$ref` (pydantic-ai issues 7728 and 12077).
- Reasoning is always on, so a request for thinking off sends no effort rather
  than `reasoning_effort='none'`. Both models answer 400 to `none` ("requires
  adaptive thinking"); `low`, `high`, `xhigh`, `minimal` and `max` were accepted
  on both when probed on 2026-12-11, which is why `max` is passed through.
"""

from __future__ import annotations

import functools
import os
from typing import TYPE_CHECKING

from pydantic_ai.exceptions import UserError
from pydantic_ai_pax.plugins import ModelProvider, Plugin

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_ai.models import Model
    from pydantic_ai.profiles import ModelProfile

BASE_URL = 'https://api.minimax.io/v1'
"""MiniMax's OpenAI-compatible endpoint, unless `MINIMAX_BASE_URL` says otherwise."""

KEY_NAME = 'MINIMAX_API_KEY'
"""The environment variable, or the `/keys` entry, holding the API key."""

MODELS = ('MiniMax-M4', 'MiniMax-M3.1-Flash', 'DeepSeek-Flash')
"""The models `/model add` and `/set model` offer under the prefix."""


@functools.cache
def _profile() -> ModelProfile:
    """What every MiniMax model gets, built on first use so plugin loading stays light."""
    from pydantic_ai.profiles import InlineDefsJsonSchemaTransformer
    from pydantic_ai.profiles.openai import OpenAIModelProfile

    return OpenAIModelProfile(
        json_schema_transformer=InlineDefsJsonSchemaTransformer,
        supports_thinking=True,
        thinking_always_enabled=True,
        openai_chat_supports_max_reasoning_effort=True,
        context_window=1_000_000,
    )


def _api_key() -> str:
    """The key from the environment, or else from `/keys`; an error naming both when neither has one."""
    key = os.environ.get(KEY_NAME)
    if key:
        return key
    from pydantic_ai_pax.config.api_keys import load_keys

    saved = load_keys().get(KEY_NAME)
    if saved is not None:
        return saved.get_secret_value()
    raise UserError(f'MiniMax needs an API key: export {KEY_NAME}, or save one under that name in /keys.')


def resolve(name: str) -> Model:
    """Build `minimax:NAME` for the name given without its prefix."""
    from pydantic_ai.models.openai import OpenAIChatModel
    from pydantic_ai.providers.openai_compatible import OpenAICompatibleProvider

    provider = OpenAICompatibleProvider(
        'minimax',
        base_url=os.environ.get('MINIMAX_BASE_URL', BASE_URL),
        api_key=_api_key(),
        profile=_profile(),
    )
    return OpenAIChatModel(name, provider=provider)


PROVIDER = ModelProvider(prefix='minimax', resolve=resolve, models=MODELS, settings_from='openai-chat')


class MiniMax(Plugin):
    """Runs MiniMax's OpenAI-compatible models under `minimax:`."""

    def get_model_providers(self) -> Sequence[ModelProvider]:
        return (PROVIDER,)
