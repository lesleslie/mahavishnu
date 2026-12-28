"""Workaround for an upstream Pax rendering issue: plugin-rendered tool headers.

A plugin that draws a tool-call header for ``FunctionToolCallEvent`` leaves
``ToolOutput``'s header state (``_labels`` / ``_owed`` / ``_blank_owed``) unset
and gets the standalone trailing blank line that ``print_renderable`` adds,
so a suppressed event (an empty ``Group()``) adds another blank line and a
default-following result row loses its call label.

This patch teaches ``StreamRenderer._render_with_plugins`` to:

- swallow an empty renderable without printing anything (no trailing blank),
- register a header-shaped renderable (``.name`` / ``.summary``, such as
  ``run_summary._ToolHeader``) as a real ``ToolOutput`` header for its call:
  pay any previous owed blank line, print the header without a trailing
  blank, and record the label/owed state so result rows sit tight under it or
  name their call when they land after other output,
- use the Penny launcher's live-dot hooks when it installed them on
  ``StreamRenderer``, so a header that opts in (``_penny_header``) still renders
  as a live ``MarkdownBlock`` that pulses and settles instead of a static row.

Remove when upstream provides a supported shell-header hook.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic_ai.messages import FunctionToolCallEvent
from pydantic_ai_pax.plugins import Plugin
from pydantic_ai_pax.ui.rendering.rendering import StreamRenderer
from pydantic_ai_pax.ui.rendering.task_failures import print_row
from rich.console import Group, RenderableType
from rich.text import Text

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_ai.capabilities import AgentCapability

_ORIGINAL_ATTR = "_pax_render_layout_original_render_with_plugins"


def _is_empty(renderable: RenderableType) -> bool:
    if isinstance(renderable, Group):
        return all(_is_empty(child) for child in renderable.renderables)
    if isinstance(renderable, Text):
        return not renderable.plain.strip()
    return False


def _header_label(renderable: RenderableType) -> str | None:
    """A result-row label for a plugin-drawn header, or `None` if not header-shaped."""
    name = getattr(renderable, "name", None)
    if not isinstance(name, str):
        return None
    summary = getattr(renderable, "summary", None)
    if not isinstance(summary, str) or not summary:
        return name
    return f"{name} · {summary}"


def install() -> None:
    """Patch `StreamRenderer._render_with_plugins` (idempotent across reloads)."""
    original = getattr(StreamRenderer, _ORIGINAL_ATTR, None)
    if original is None:
        original = StreamRenderer._render_with_plugins
        setattr(StreamRenderer, _ORIGINAL_ATTR, original)

    async def _render_with_plugins(self, event):
        for renderer in self._renderers:
            renderable = renderer(event)
            if renderable is None:
                continue
            if _is_empty(renderable):
                return True
            await self._before_plugin_renderable(event)
            if isinstance(event, FunctionToolCallEvent):
                label = _header_label(renderable)
                call_id = event.part.tool_call_id
                if label is not None and call_id is not None:
                    self._compaction.cancel()
                    await self.finish()
                    self.stop_loading()
                    tool_output = self._tool_output
                    tool_output.separate()
                    eligible = getattr(self, "_penny_live_header_eligible", None)
                    render_live = getattr(self, "_penny_render_live_header", None)
                    if (
                        callable(eligible)
                        and callable(render_live)
                        and eligible(event, renderable)
                    ):
                        render_live(event, renderable)
                    else:
                        print_row(self.console, renderable)
                    tool_output._labels[call_id] = label
                    tool_output._owed = call_id
                    tool_output._blank_owed = True
                    return True
            await self.print_renderable(renderable)
            return True
        return False

    StreamRenderer._render_with_plugins = _render_with_plugins


class RenderLayoutFix(Plugin):
    """Register a plugin header as a ToolOutput header, and swallow empty renderables."""

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        install()
        return ()
