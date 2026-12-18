"""Drop-in policy for the dedicated headless Pax worker profile."""

from __future__ import annotations

import sys
from typing import Literal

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
        # Pax reports exceptions in end hooks but carries on, so the turn is
        # marked failed before the history is inspected: a broken inspection
        # fails closed rather than passing a task nobody verified.
        _mark(event, "failed", "Vishnu could not verify Pax tool outcomes")
        try:
            denied = _denied(event)
        except Exception as exc:
            _fail(event, f"Vishnu could not verify Pax tool outcomes: {exc}")
            return
        if denied:
            _fail(event, "Vishnu Pax tool permission denied")
        else:
            _mark(event, "completed", None)


def _denied(event: TurnEnd) -> bool:
    """Whether any tool call in this turn was denied."""
    assert event.result is not None
    return any(
        isinstance(part, ToolReturnPart) and part.outcome == "denied"
        for message in event.result.new_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
    )


def _fail(event: TurnEnd, message: str) -> None:
    """Fail the turn, however this Pax build allows a plugin to fail one.

    Pax 0.81 hands the plugin a mutable ``TurnEnd``, so the turn is marked
    failed there. Pax 0.82 froze it: a plugin can no longer change a finished
    turn, and the plugin loader reports a hook's exception and carries on, so
    a denied tool call would be reported as a successful task. ``SystemExit``
    is not an ``Exception``, so the loader does not swallow it, and the worker
    exits non-zero -- the failure the fleet reads.
    """
    try:
        event.outcome = "failed"
        event.error = RuntimeError(message)
    except AttributeError:
        # FrozenInstanceError is an AttributeError, so this covers both the
        # frozen event of Pax 0.82 and anything else that refuses the write.
        print(message, file=sys.stderr)
        raise SystemExit(1) from None


def _mark(
    event: TurnEnd, outcome: Literal["completed", "failed"], message: str | None
) -> None:
    """Set the turn's outcome, where the event still lets a plugin set it."""
    try:
        event.outcome = outcome
        event.error = RuntimeError(message) if message else None
    except AttributeError:
        # The event is frozen; nothing to mark, and nothing to undo.
        pass
