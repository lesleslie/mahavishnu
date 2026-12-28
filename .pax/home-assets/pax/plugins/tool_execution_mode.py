"""Choose how one model step's tool calls execute and stream events.

Pydantic AI's public `Agent.parallel_tool_call_execution_mode(mode)` controls a run's
tool scheduling:

- ``parallel`` (default): run tool calls concurrently, yielding events as each
  tool completes.
- ``sequential``: run tool calls one at a time in call order (serialises every batch).
- ``parallel_ordered_events``: run tool calls concurrently, deferring function-tool
  result events until calls complete in order. Tool-emitted capability events
  (``ctx.emit``: file diffs, shell result rows) still stream live as they arrive.

Pax does not expose this as a setting, so this drop-in plugin wraps each agent run in a
`wrap_run` capability, reading the saved mode on every run. It defaults to ``parallel``
(Pax's current behaviour). Install by copying this file to
``~/.config/pydantic-ai-pax/plugins/tool_execution_mode.py``; configure with
``/plugins configure tool_execution_mode``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent, RunContext
from pydantic_ai.capabilities import AbstractCapability, WrapRunHandler
from pydantic_ai_pax.plugins import (
    DepsT,
    FieldRow,
    ModelFieldSource,
    Plugin,
    SettingsMenu,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pydantic_ai.capabilities import AgentCapability
    from pydantic_ai.run import AgentRunResult

_MODE_DESCRIPTION = (
    "How tool calls in one model step execute: parallel (run concurrently, stream as each "
    "completes), sequential (one at a time in call order), or parallel_ordered_events "
    "(run concurrently, defer function-tool result events until calls complete in order)."
)


class ToolExecutionModeSettings(BaseModel):
    """Validated preferences for the tool_execution_mode plugin."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    mode: Literal["parallel", "sequential", "parallel_ordered_events"] = Field(
        default="parallel", description=_MODE_DESCRIPTION
    )


_MODE_ROW = FieldRow(
    key="mode",
    label="Tool execution mode",
    description=_MODE_DESCRIPTION,
    default="parallel",
    choices=("parallel", "sequential", "parallel_ordered_events"),
)


@dataclass
class _ToolExecutionModeRun(AbstractCapability[DepsT]):
    """Wrap each run in the configured pydantic-ai tool execution mode."""

    plugin: ToolExecutionMode[DepsT]

    async def wrap_run(
        self, ctx: RunContext[DepsT], *, handler: WrapRunHandler
    ) -> AgentRunResult[Any]:
        mode = self.plugin.current_settings().mode
        if mode == "parallel":
            return await handler()
        with Agent.parallel_tool_call_execution_mode(mode):
            return await handler()


class ToolExecutionMode(Plugin[ToolExecutionModeSettings, DepsT]):
    """Expose pydantic-ai's tool-call execution mode as a Pax setting."""

    def get_capabilities(self) -> Sequence[AgentCapability[DepsT]]:
        return (_ToolExecutionModeRun(self),)

    def settings_menu(self) -> SettingsMenu:
        return SettingsMenu(
            source=ModelFieldSource(
                self.host,
                ToolExecutionModeSettings,
                title="Tool execution mode",
                rows=(_MODE_ROW,),
            )
        )
