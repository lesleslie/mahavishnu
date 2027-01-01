"""Tidy and color the footer's built-in fields to match the iTerm2 HUD.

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

State colors use the active theme's roles: workspace trust is green (`trusted`)
or red (`untrusted`), and the context figure is colored against the real
auto-compact ceiling (`compaction.threshold_tokens`, else `threshold` x window,
capped at the window): green below 75%, yellow 75% to below 90%, red 90% or
above, and bold red at or above the ceiling. Estimated values use the same
bands and unknown values stay muted. That keeps a locally capped window (for
example 512k on a 1M model) red before the auto-compact limit rather than at
the unreachable model window.

Remove when upstream gives plugins a way to repaint the built-in footer
fields.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from pydantic_ai_pax.plugins import Plugin
from pydantic_ai_pax.ui.rendering import theme
from pydantic_ai_pax.ui.rendering.status import Status

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_ai.capabilities import AgentCapability

_ORIGINAL_ATTR = "_pax_activity_prefix_original_fields"
_DEFAULT_THRESHOLD = 0.85
_TRUST_STYLES = {"trusted": theme.SUCCESS, "untrusted": theme.ERROR}
_HOST: Any = None


def _space_model_prefix(text: str) -> str:
    """Put a space after the provider colon, e.g. `minimax:DeepSeek-Flash`."""
    prefix, sep, rest = text.partition(":")
    if sep and rest and not rest.startswith(" "):
        return f"{prefix}: {rest}"
    return text


def _colon_workspace(parts: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Join the workspace path and trust state with `: ` instead of ` | `."""
    return [(style, ": " if text == " | " else text) for style, text in parts]


def _context_ceiling(host: Any, window: int | None) -> int | None:
    """Tokens at which auto-compaction triggers, capped at the displayed window."""
    if window is None or window <= 0:
        return None
    plugins = getattr(host, "plugins", None) if host is not None else None
    if plugins is None:
        threshold = _DEFAULT_THRESHOLD
        ceiling = int(threshold * window)
        return max(1, min(ceiling, window))
    try:
        from pydantic_ai_pax.builtin_plugins.compaction import CompactionSettings
        from pydantic_ai_pax.plugins import enabled_settings

        settings = enabled_settings(plugins, "compaction", CompactionSettings)
    except Exception:  # noqa: BLE001 - optional plugin settings lookup
        settings = None
    if settings is None:
        return window
    tokens = settings.threshold_tokens
    if tokens is not None and tokens > 0:
        ceiling = int(tokens)
    else:
        try:
            threshold = float(settings.threshold)
        except TypeError, ValueError:
            threshold = _DEFAULT_THRESHOLD
        if not 0 < threshold <= 1:
            threshold = _DEFAULT_THRESHOLD
        ceiling = int(threshold * window)
    return max(1, min(ceiling, window))


def _context_style(shown: Status, host: Any) -> str:
    """Color the context figure against the auto-compact ceiling."""
    tokens = shown.context_tokens
    ceiling = _context_ceiling(host, shown.window)
    if tokens is None or ceiling is None:
        return theme.MUTED
    fraction = tokens / ceiling
    if fraction >= 1.0:
        return f"bold {theme.ERROR}"
    if fraction >= 0.90:
        return theme.ERROR
    if fraction >= 0.75:
        return theme.WARNING
    return theme.SUCCESS


def _style_trust(parts: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Color the trusted/untrusted word, leaving path and separators muted."""
    return [(_TRUST_STYLES.get(text.strip(), style), text) for style, text in parts]


def _recolor_context(parts: list[tuple[str, str]], style: str) -> list[tuple[str, str]]:
    """Recolor the context figure in either the labelled or shortened form."""
    if len(parts) == 1:
        return [(style, parts[0][1])]
    if len(parts) >= 2:
        return [parts[0], (style, parts[1][1]), *parts[2:]]
    return parts


def install(host: Any = None) -> None:
    """Tidy and color the activity, model, workspace, and context fields."""
    global _HOST
    _HOST = host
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
        shown = self if self.interrupting is not None else (self.sub_agent() or self)
        context_style = _context_style(shown, _HOST)
        for collection in (fields, shorter):
            if workspace := collection.get("workspace"):
                collection["workspace"] = _style_trust(_colon_workspace(workspace))
            if context := collection.get("context"):
                collection["context"] = _recolor_context(context, context_style)
        return fields, shorter

    Status._fields = _fields


class ActivityPrefix(Plugin):
    """Prefix the footer's bare activity states with `pax:` and color its states."""

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        install(self.host)
        return ()
