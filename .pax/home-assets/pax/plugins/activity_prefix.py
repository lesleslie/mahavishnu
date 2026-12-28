"""Tidy the footer's built-in fields to match the iTerm2 HUD.

Upstream paints every `activity` state bare (`ready`, `tool: shell`). The HUD
(`~/.config/pydantic-ai-pax/iterm2/helper.py`) prefixes the bare state word
and leaves tool rows bare. This patch gives the footer's `activity` field the
same rule: every state word without a detail label (`pax: ready`,
`pax: working`, `pax: thinking`, `pax: responding`, `pax: compacting`,
`pax: interrupting`) is prefixed; detail states (`tool: shell`,
`running: grep`, `interrupting: <stage>`) stay bare.

Two rendering nits are also fixed here: the `model` field separates its
provider prefix from the model name with a space (`minimax: DeepSeek-Flash`),
and the `workspace` field joins the path and trust state with a colon
(`~/Projects/mahavishnu: trusted`) instead of ` | `.

Remove when upstream gives plugins a way to repaint the built-in footer
fields.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic_ai_pax.plugins import Plugin
from pydantic_ai_pax.ui.rendering.status import Status

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_ai.capabilities import AgentCapability

_ORIGINAL_ATTR = "_pax_activity_prefix_original_fields"


def _space_model_prefix(text: str) -> str:
    """Put a space after the provider colon, e.g. `minimax:DeepSeek-Flash`."""
    prefix, sep, rest = text.partition(":")
    if sep and rest and not rest.startswith(" "):
        return f"{prefix}: {rest}"
    return text


def _colon_workspace(parts: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Join the workspace path and trust state with `: ` instead of ` | `."""
    return [(style, ": " if text == " | " else text) for style, text in parts]


def install() -> None:
    """Tidy the activity, model, and workspace fields (idempotent across reloads)."""
    original = getattr(Status, _ORIGINAL_ATTR, None)
    if original is None:
        original = Status._fields
        setattr(Status, _ORIGINAL_ATTR, original)

    def _fields(self):
        fields, shorter = original(self)
        parts = fields.get("activity") or []
        if parts and ": " not in parts[0][1]:
            style, text = parts[0]
            fields["activity"] = [(style, f"pax: {text}"), *parts[1:]]
        if model := fields.get("model"):
            fields["model"] = [
                (style, _space_model_prefix(text)) for style, text in model
            ]
        for collection in (fields, shorter):
            if workspace := collection.get("workspace"):
                collection["workspace"] = _colon_workspace(workspace)
        return fields, shorter

    Status._fields = _fields


class ActivityPrefix(Plugin):
    """Prefix the footer's bare activity states with `pax:`."""

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        install()
        return ()
