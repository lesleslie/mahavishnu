"""Open every tool-using turn with a short restatement and plan, as Claude Code does.

Claude Code's model says what it understood and how it is about to tackle the
prompt before the first tool call, so the user can redirect it before the work
starts. Pax's stock instructions only say to finish long-running work before
replying, and a model often goes straight to tool calls.

This plugin adds the rule twice: as an instruction, and as a request-scoped
reminder on the first model request of each run (each submitted prompt is a
run), so it also lands at the tail of the request for models that pay more
attention there. It costs no extra model call; the text is the model's own
reply, streamed like any other.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic_ai.capabilities import AgentCapability, Capability
from pydantic_ai_harness import SystemReminders
from pydantic_ai_harness.system_reminders import Reminder
from pydantic_ai_pax.plugins import Plugin

PREAMBLE_INSTRUCTIONS = (
    'Required when a turn uses tools: before your first tool call, write one or two short plain sentences to the user. '
    'Restate what you understand they are asking, and say how you intend to approach it, for example '
    '"I will check how the plugin loader reads drop-in files, then add the new instruction there." '
    'The sentences must come before the tool call, not after the work is done, so the user can see the direction and '
    'redirect you before it starts. They are a heads-up, not a proposal: continue working immediately without waiting '
    'for confirmation. Skip the sentences only when the prompt needs no tools.'
)
"""Added to the agent's instructions so a tool-using turn opens with a restatement and plan."""

PREAMBLE_REMINDER = (
    'Before your first tool call on this prompt, write one or two short sentences telling the user what you understood '
    'they are asking and how you will approach it. Do not call a tool first; then carry on without waiting for approval.'
)
"""The same rule at the tail of the first request, where a model that skims instructions still sees it."""


class Preamble(Plugin):
    """Ask the model to say what it understood and how it will proceed before its first tool call."""

    def get_capabilities(self) -> Sequence[AgentCapability[None]]:
        return (
            Capability[None](instructions=PREAMBLE_INSTRUCTIONS),
            SystemReminders(reminders=[Reminder(PREAMBLE_REMINDER, interval=1, max_fires=1, tag=None)]),
        )
