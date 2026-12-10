"""The dispatch-failure verdict, and the retry that backs it.

A review that never arrived is not a review that objected. The
dispatcher synthesises its own ``<verdict>`` block when the pool
refuses a task, and the pipeline used to read that block as a
``block`` -- so a saturated worker pool looked exactly like a
reviewer rejecting the change, and the merge stopped on a verdict
nobody wrote.

These tests pin the distinction, and the retry that makes the
distinction rare rather than routine.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mahavishnu.core import merge_to_main
from mahavishnu.core.merge_to_main import (
    DISPATCH_FAILED_PERMANENT_PREFIX,
    DISPATCH_FAILED_PREFIX,
)

if TYPE_CHECKING:
    import pytest

#: The three reviewers the ensemble dispatches to.
_POOL = ["performance-review-specialist"]


def _dispatch_failure(prefix: str = DISPATCH_FAILED_PREFIX, retry_after: int = 1) -> str:
    """The verdict block the dispatcher synthesises for a refused task.

    The dispatcher writes ``decision: block`` because the parser only
    knew three decisions; the note is what says the dispatch failed
    rather than a reviewer objecting.
    """
    return (
        "<verdict>decision: block note: "
        f"{prefix}[retry_after={retry_after}] (limit: 4) the pool reported "
        "status 'rate_limited'</verdict>"
    )


class TestDispatchFailureIsNotAVerdict:
    def test_a_dispatch_failure_is_an_error_rather_than_a_block(self) -> None:
        """The pool refusing a task is not a reviewer objecting to the code.

        The dispatcher's own failure report was read as a ``block``,
        which said a reviewer rejected the change when nobody was
        asked. The review did not happen, and it carries its own
        decision.
        """
        result = merge_to_main.parse_verdict(_dispatch_failure())

        assert result["decision"] == "error"

    def test_a_permanent_dispatch_failure_is_an_error_too(self) -> None:
        """A refusal that will not change between attempts is still an error.

        It is not retried -- the pool refused the task's shape -- but
        the verdict still says the review did not happen.
        """
        result = merge_to_main.parse_verdict(_dispatch_failure(DISPATCH_FAILED_PERMANENT_PREFIX))

        assert result["decision"] == "error"

    def test_a_reviewers_own_block_is_still_a_block(self) -> None:
        """The demotion is narrow: only the dispatcher's own reports move."""
        result = merge_to_main.parse_verdict(
            "<verdict>decision: block note: security vulnerability in the auth path"
            "</verdict>"
        )

        assert result["decision"] == "block"

    def test_a_malformed_reply_is_an_error_rather_than_a_block(self) -> None:
        """A reply that cannot be read is a review that did not happen."""
        result = merge_to_main.parse_verdict("no verdict marker here, just prose")

        assert result["decision"] == "error"

    def test_an_unknown_decision_word_is_an_error(self) -> None:
        """A decision word the pipeline does not know is unreadable, not a block."""
        result = merge_to_main.parse_verdict("<verdict>decision: maybe note: unsure</verdict>")

        assert result["decision"] == "error"

    def test_a_pass_is_still_a_pass(self) -> None:
        """The demotion does not touch a verdict that was really read."""
        result = merge_to_main.parse_verdict("<verdict>decision: pass note: ok</verdict>")

        assert result["decision"] == "pass"


class TestAggregationTreatsAnErrorSeparately:
    def test_two_passes_and_an_error_is_an_error(self) -> None:
        """The ensemble did not complete, so the merge does not proceed.

        The quorum is two passes, but the third reviewer was never
        reached, so the review as a whole is incomplete. The outcome
        says that, rather than reading as a rejection.
        """
        verdicts = [
            {"decision": "pass", "note": ""},
            {"decision": "pass", "note": ""},
            {"decision": "error", "note": "the dispatch failed"},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "error"

    def test_a_reviewer_objection_outranks_an_error(self) -> None:
        """A real objection still stops the merge outright."""
        verdicts = [
            {"decision": "block", "note": "security"},
            {"decision": "pass", "note": ""},
            {"decision": "error", "note": "the dispatch failed"},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "block"

    def test_three_passes_still_proceed(self) -> None:
        """The quorum rule is unchanged."""
        verdicts = [{"decision": "pass", "note": ""} for _ in range(3)]

        assert merge_to_main.aggregate_verdicts(verdicts) == "proceed"

    def test_one_pass_and_two_errors_is_an_error(self) -> None:
        """A single review is not a quorum, whatever the other two were."""
        verdicts = [
            {"decision": "pass", "note": ""},
            {"decision": "error", "note": "the dispatch failed"},
            {"decision": "error", "note": "the dispatch failed"},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "error"


class TestTheRetryActuallyRetries:
    def test_a_refused_dispatch_is_retried_until_it_succeeds(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A reviewer that was refused once gets another attempt.

        The pool refusing a task says nothing about the code, so the
        dispatch is tried again rather than being recorded as an
        objection.
        """
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", lambda _s: None)
        attempts: dict[str, int] = {}

        def dispatcher(agent: str, _prompt: str) -> str:
            attempts[agent] = attempts.get(agent, 0) + 1
            if attempts[agent] == 1:
                return _dispatch_failure()
            return "<verdict>decision: pass note: ok</verdict>"

        results = merge_to_main.run_review(
            "python-pro",
            _POOL,
            "review this diff",
            dispatcher,
        )

        assert [r["decision"] for r in results] == ["pass", "pass", "pass"]

    def test_the_retry_budget_is_wider_than_two_attempts(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The budget is wide enough to outlast a saturated window.

        Two attempts against a pool that was refusing for a minute did
        not clear it, so the budget is now wider than the old two.
        """
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", lambda _s: None)
        calls = 0

        def dispatcher(_agent: str, _prompt: str) -> str:
            nonlocal calls
            calls += 1
            return _dispatch_failure()

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert merge_to_main.REVIEW_RETRY_ATTEMPTS >= 4
        assert calls == 3 * merge_to_main.REVIEW_RETRY_ATTEMPTS

    def test_the_retry_waits_longer_on_each_attempt(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Each retry waits longer than the last.

        The first retry waits exactly what the pool asked for -- that
        is the only information the pool has. Each one after it waits
        a little longer, because the window the pool named is shared
        and the caller that follows can take the slot again before the
        retry arrives.
        """
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)

        def dispatcher(_agent: str, _prompt: str) -> str:
            return _dispatch_failure()

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert waits
        assert max(waits) > min(waits)
        assert max(waits) - min(waits) >= merge_to_main.REVIEW_RETRY_BACKOFF_SECONDS

    def test_the_first_retry_waits_exactly_what_the_pool_asked_for(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The pool's advice is not overridden on the first retry.

        It names the moment its window opens, and a caller that waits
        longer than that is ignoring the only information the pool has.
        """
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)
        attempts: dict[str, int] = {}

        def dispatcher(agent: str, _prompt: str) -> str:
            attempts[agent] = attempts.get(agent, 0) + 1
            if attempts[agent] == 1:
                return _dispatch_failure(retry_after=30)
            return "<verdict>decision: pass note: ok</verdict>"

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert waits == [30.0, 30.0, 30.0]

    def test_a_large_pool_advice_is_honoured(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When the pool asks for a long wait, the pipeline takes it."""
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)

        def dispatcher(_agent: str, _prompt: str) -> str:
            return _dispatch_failure(retry_after=42)

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert waits
        assert all(wait >= 42 for wait in waits)
