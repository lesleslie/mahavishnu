"""The ensemble settles as soon as the outcome is fixed.

Waiting for every reviewer costs the stage's budget even when the
answers already in hand decide the merge. A block settles the round
regardless of the rest because it outranks every other verdict and
already carries a finding; an unsafe, unreadable, needs_adjustment or
error reply does not, because a pending reviewer could still return a
block that outranks it.
"""

from __future__ import annotations

import threading
import time
from typing import TYPE_CHECKING

from mahavishnu.core import merge_to_main
from mahavishnu.core.merge_to_main import (
    DECISION_NOT_AWAITED,
    DISPATCH_FAILED_PERMANENT_PREFIX,
    DISPATCH_FAILED_PREFIX,
    REVIEW_RETRY_ATTEMPTS,
    DispatchFailure,
    aggregate_verdicts,
    run_review,
)

if TYPE_CHECKING:
    import pytest


def _by_agent(results: list[dict[str, object]]) -> dict[str, dict[str, object]]:
    return {str(record["agent"]): record for record in results}


class TestTheEnsembleSettlesAsSoonAsTheOutcomeIsFixed:
    def test_a_block_returns_the_round_without_waiting_for_the_rest(self) -> None:
        never = threading.Event()

        def dispatcher(agent: str, prompt: str) -> str:
            if agent == "python-pro":
                return "<verdict>decision: block note: security</verdict>"
            never.wait()
            return "<verdict>decision: pass note: late</verdict>"

        started = time.monotonic()
        results = run_review("python-pro", ["generalist"], "prompt", dispatcher)
        elapsed = time.monotonic() - started

        assert elapsed < 2.0
        by_agent = _by_agent(results)
        assert by_agent["python-pro"]["decision"] == "block"
        for agent in ("critical-audit-specialist", "generalist"):
            record = by_agent[agent]
            assert record["decision"] == DECISION_NOT_AWAITED
            note = str(record["note"])
            assert not note.startswith(DISPATCH_FAILED_PREFIX)
            assert not merge_to_main._is_retryable(note)
            assert "not awaited" in note
        assert aggregate_verdicts(results) == "block"

    def test_an_unreadable_reply_does_not_settle_while_a_block_can_arrive(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_sleep = time.sleep
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.time.sleep", lambda _seconds: None
        )
        never = threading.Event()
        calls: list[str] = []

        def dispatcher(agent: str, prompt: str) -> str:
            calls.append(agent)
            if agent == "python-pro":
                return "the reviewer never answered"
            if agent == "critical-audit-specialist":
                real_sleep(0.1)
                return "<verdict>decision: block note: late finding</verdict>"
            never.wait()
            return "<verdict>decision: pass note: late</verdict>"

        results = run_review("python-pro", ["generalist"], "prompt", dispatcher)

        assert calls.count("python-pro") == REVIEW_RETRY_ATTEMPTS
        by_agent = _by_agent(results)
        assert by_agent["python-pro"]["decision"] == "unreadable"
        assert by_agent["critical-audit-specialist"]["decision"] == "block"
        assert by_agent["generalist"]["decision"] == DECISION_NOT_AWAITED
        assert aggregate_verdicts(results) == "block"

    def test_a_needs_adjustment_with_no_possible_quorum_does_not_settle(
        self,
    ) -> None:
        def dispatcher(agent: str, prompt: str) -> str | DispatchFailure:
            if agent == "python-pro":
                return "<verdict>decision: needs_adjustment note: fix it</verdict>"
            if agent == "critical-audit-specialist":
                return DispatchFailure(
                    note=(
                        f"{DISPATCH_FAILED_PERMANENT_PREFIX}worktree isolation "
                        "was requested but the dispatch ran without an "
                        "isolated checkout"
                    )
                )
            time.sleep(0.1)
            return "<verdict>decision: block note: late finding</verdict>"

        results = run_review("python-pro", ["generalist"], "prompt", dispatcher)

        by_agent = _by_agent(results)
        assert by_agent["python-pro"]["decision"] == "needs_adjustment"
        assert by_agent["critical-audit-specialist"]["decision"] == "error"
        assert by_agent["generalist"]["decision"] == "block"
        assert aggregate_verdicts(results) == "block"

    def test_an_error_does_not_settle_the_round(self) -> None:
        def dispatcher(agent: str, prompt: str) -> str | DispatchFailure:
            if agent == "python-pro":
                return DispatchFailure(
                    note=(
                        f"{DISPATCH_FAILED_PERMANENT_PREFIX}the pool reported "
                        "status 'rate_limited'"
                    )
                )
            time.sleep(0.05)
            return "<verdict>decision: pass note: ok</verdict>"

        results = run_review("python-pro", ["generalist"], "prompt", dispatcher)

        by_agent = _by_agent(results)
        assert by_agent["python-pro"]["decision"] == "error"
        assert by_agent["critical-audit-specialist"]["decision"] == "pass"
        assert by_agent["generalist"]["decision"] == "pass"
        assert aggregate_verdicts(results) == "proceed"

    def test_not_awaited_is_ignored_by_the_aggregate(self) -> None:
        assert (
            aggregate_verdicts(
                [
                    {"decision": "block", "note": "security"},
                    {"decision": DECISION_NOT_AWAITED, "note": ""},
                    {"decision": DECISION_NOT_AWAITED, "note": ""},
                ]
            )
            == "block"
        )
        assert (
            aggregate_verdicts(
                [
                    {"decision": "pass", "note": ""},
                    {"decision": "pass", "note": ""},
                    {"decision": DECISION_NOT_AWAITED, "note": ""},
                ]
            )
            == "proceed"
        )
        assert (
            aggregate_verdicts(
                [
                    {"decision": "needs_adjustment", "note": ""},
                    {"decision": DECISION_NOT_AWAITED, "note": ""},
                    {"decision": DECISION_NOT_AWAITED, "note": ""},
                ]
            )
            == "iterate"
        )
        assert (
            aggregate_verdicts(
                [
                    {"decision": "error", "note": ""},
                    {"decision": DECISION_NOT_AWAITED, "note": ""},
                    {"decision": DECISION_NOT_AWAITED, "note": ""},
                ]
            )
            == "error"
        )
