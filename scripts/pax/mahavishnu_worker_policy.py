"""Drop-in policy for the dedicated headless Pax worker profile."""

from __future__ import annotations

from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai_pax.plugins import Plugin, TurnEnd, TurnStart


class WorkerPolicy(Plugin):
    """Make permission denials fail the worker, even if the model recovers."""

    async def on_turn_start(self, event: TurnStart) -> None:
        if self.host.setting("run.permissions") != "read-only":
            event.cancel("Vishnu requires read-only Pax worker permissions")

    async def on_turn_end(self, event: TurnEnd) -> None:
        if event.outcome != "completed" or event.result is None:
            return
        # Pax reports exceptions in end hooks but carries on. Mark the turn
        # failed before inspecting history so a broken inspection fails closed.
        event.outcome = "failed"
        event.error = RuntimeError("Vishnu could not verify Pax tool outcomes")
        if any(
            isinstance(part, ToolReturnPart) and part.outcome == "denied"
            for message in event.result.new_messages()
            if isinstance(message, ModelRequest)
            for part in message.parts
        ):
            event.error = RuntimeError("Vishnu Pax tool permission denied")
        else:
            event.outcome = "completed"
            event.error = None
