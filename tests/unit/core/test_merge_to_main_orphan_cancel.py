"""A round that settles early does not orphan the dispatches it left.

Settling on a block stops the round waiting for the other reviewers,
but their dispatches are still running: without a cancel they keep a
pool slot and spend until they finish, and the cost line reads as if
they never existed. The round's stop signal reaches the dispatch, which
cancels itself, and the cost line names the in-flight reviewer.
"""

from __future__ import annotations

import asyncio
from functools import partial
import threading
import time
from typing import TYPE_CHECKING

from mahavishnu.core import merge_review_dispatcher, merge_to_main
from mahavishnu.core.merge_to_main import (
    DECISION_NOT_AWAITED,
    DispatchFailure,
    _default_dispatcher,
    _format_review_costs,
    _not_awaited_record,
    aggregate_verdicts,
    run_review,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class TestTheRoundCancelsTheDispatchesItStoppedAwaiting:
    def test_settling_on_a_block_signals_the_pending_dispatches(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cancelled: list[str] = []
        lock = threading.Lock()

        def fake_dispatch(
            agent: str,
            prompt: str,
            *,
            worktree: dict[str, object] | None = None,
            timeout: float | None = None,
            cancel: threading.Event | None = None,
            steer_dir: Path | None = None,
        ) -> str | DispatchFailure:
            if agent == "python-pro":
                return "<verdict>decision: block note: security</verdict>"
            assert cancel is not None
            # A dispatch that would otherwise run for the whole stage.
            if cancel.wait(timeout=10.0):
                with lock:
                    cancelled.append(agent)
                return DispatchFailure(note="cancelled")
            return "<verdict>decision: pass note: late</verdict>"

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.dispatch_review", fake_dispatch
        )

        started = time.monotonic()
        results = run_review(
            "python-pro",
            ["generalist"],
            "prompt",
            partial(_default_dispatcher, deadline=time.monotonic() + 7200.0),
        )

        assert aggregate_verdicts(results) == "block"
        pending = [r["agent"] for r in results if r["decision"] == DECISION_NOT_AWAITED]
        assert len(pending) == 2
        deadline = time.monotonic() + 5.0
        while len(cancelled) < 2 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert sorted(cancelled) == sorted(pending)
        assert time.monotonic() - started < 5.0

    def test_an_in_flight_dispatch_cancels_itself_on_the_stop_signal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            merge_review_dispatcher, "DISPATCH_CANCEL_POLL_SECONDS", 0.01
        )
        call_cancelled = threading.Event()

        async def hung_call(*_args: object, **_kwargs: object) -> object:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                call_cancelled.set()
                raise
            return None

        monkeypatch.setattr(merge_review_dispatcher, "_call_tool_over_http", hung_call)
        stop = threading.Event()
        threading.Timer(0.1, stop.set).start()

        started = time.monotonic()
        reply = merge_review_dispatcher.dispatch_review(
            "python-pro",
            "prompt",
            mcp_url="http://localhost:1/mcp",
            timeout=3600.0,
            cancel=stop,
        )

        assert time.monotonic() - started < 5.0
        assert isinstance(reply, merge_to_main.DispatchFailure)
        assert merge_review_dispatcher.DISPATCH_CANCELLED_NOTE in reply.note
        assert call_cancelled.is_set()

    def test_a_dispatch_is_not_made_once_the_round_has_stopped(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def must_not_be_called(*_args: object, **_kwargs: object) -> object:
            raise AssertionError("the dispatch was made after the round stopped")

        monkeypatch.setattr(
            merge_review_dispatcher, "_call_tool_over_http", must_not_be_called
        )
        stop = threading.Event()
        stop.set()

        reply = merge_review_dispatcher.dispatch_review(
            "python-pro", "prompt", mcp_url="http://localhost:1/mcp", cancel=stop
        )

        assert isinstance(reply, merge_to_main.DispatchFailure)
        assert merge_review_dispatcher.DISPATCH_CANCELLED_NOTE in reply.note


class TestTheCostLineNamesTheInFlightReviewer:
    def test_a_not_awaited_reviewer_is_reported_as_in_flight(self) -> None:
        record = _not_awaited_record("generalist", 12.0)
        assert "in flight" in record["note"]

        costs = _format_review_costs(
            [
                {
                    "agent": "python-pro",
                    "decision": "block",
                    "usage": None,
                    "total_cost_usd": 1.5,
                    "duration_ms": 1000,
                    "num_turns": 3,
                },
                record,
            ]
        )

        assert costs is not None
        assert "python-pro: duration_ms=1000" in costs
        assert "generalist: in flight" in costs
        assert "unmeasured" in costs

    def test_only_unmeasured_answers_still_print_nothing(self) -> None:
        assert (
            _format_review_costs(
                [{"agent": "python-pro", "decision": "pass", "note": "ok"}]
            )
            is None
        )
