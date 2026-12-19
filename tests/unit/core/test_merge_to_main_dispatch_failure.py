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
    DISPATCH_FAILED_PREFIX,
    DispatchFailure,
)

if TYPE_CHECKING:
    import pytest

#: The three reviewers the ensemble dispatches to.
_POOL = ["performance-review-specialist"]


def _dispatch_failure(
    prefix: str = DISPATCH_FAILED_PREFIX, retry_after: int = 1
) -> DispatchFailure:
    """The dispatcher's failure value for a refused task.

    It travels as a value rather than as a verdict block, so the parser
    cannot confuse it with a reviewer's answer.
    """
    return DispatchFailure(
        note=(
            f"{prefix}[retry_after={retry_after}] (limit: 4) the pool reported "
            "status 'rate_limited'"
        )
    )


class TestDispatchFailureIsNotAVerdict:
    def test_a_dispatch_failure_travels_as_a_value(self) -> None:
        """The pipeline's own failure is a value, not a shape of text.

        The dispatcher used to synthesise a verdict block, and the
        parser told it apart from a reviewer's answer by looking for a
        prefix in the note -- a string that also appears in the source
        the reviewer is reading. A reply that quoted the prefix had
        its own verdict demoted, and once the demotion stopped vetoing
        a quorum, a quoted prefix was enough to open the gate.
        """
        failure = _dispatch_failure()

        assert isinstance(failure, DispatchFailure)

    def test_the_pipeline_records_its_own_failure_as_the_error_verdict(self) -> None:
        """The demotion happens where the provenance is known.

        The review loop is handed the dispatcher's failure as a value,
        so it can record it as the error verdict -- the review did not
        happen -- without any text-sniffing at all.
        """

        def dispatcher(agent: str, prompt: str) -> str | DispatchFailure:
            return _dispatch_failure()

        results = merge_to_main.run_review(
            "python-pro", ["generalist"], "prompt", dispatcher
        )

        assert all(r["decision"] == "error" for r in results)

    def test_a_vetoing_failure_is_recorded_as_the_unsafe_decision(self) -> None:
        """The link between the dispatcher's veto and the aggregate.

        The dispatcher says a failure vetoes; the review loop turns
        that into the ``unsafe`` decision; the aggregate refuses to
        reach a quorum over it. Each layer is pinned on its own, and
        this pins the wire between the first two — without it, a veto
        that the loop ignored would be recorded as an ordinary error
        and the merge would proceed on the other two reviewers.
        """

        def dispatcher(agent: str, prompt: str) -> str | DispatchFailure:
            return DispatchFailure(
                note=(
                    f"{DISPATCH_FAILED_PREFIX}worktree isolation was "
                    "requested but the dispatch ran without an isolated "
                    "checkout"
                ),
                veto=True,
            )

        results = merge_to_main.run_review(
            "python-pro", ["generalist"], "prompt", dispatcher
        )

        # An unsafe reply does not settle the round while a pending
        # reviewer could outrank it with a block, so every reviewer's
        # unsafe record is collected.
        assert merge_to_main.aggregate_verdicts(results) == "unsafe"
        assert all(r["decision"] == "unsafe" for r in results)

    def test_a_reviewers_note_that_quotes_the_prefix_is_not_demoted(self) -> None:
        """A reviewer's own block is never demoted by the shape of its note.

        This is the case the prefix made dangerous: the diff under
        review carries the prefix as a literal, so a reviewer can quote
        it -- and a demotion would turn its objection into the
        pipeline's own error, which is a non-veto under a quorum.
        """
        result = merge_to_main.parse_verdict(
            "<verdict>decision: block note: the dispatch failed: "
            "but the auth path is unsafe</verdict>"
        )

        assert result["decision"] == "block"

    def test_a_reviewers_own_block_is_still_a_block(self) -> None:
        """The demotion is narrow: only the dispatcher's own reports move."""
        result = merge_to_main.parse_verdict(
            "<verdict>decision: block note: security vulnerability in the auth path"
            "</verdict>"
        )

        assert result["decision"] == "block"

    def test_a_malformed_reply_is_unreadable_rather_than_a_block(self) -> None:
        """A reply that cannot be read is a review whose answer is unknown.

        It is NOT the dispatch family's ``error``: a reviewer DID
        answer, and the pipeline cannot tell whether it objected. So it
        vetoes, where the dispatch family's error does not.
        """
        result = merge_to_main.parse_verdict("no verdict marker here, just prose")

        assert result["decision"] == "unreadable"

    def test_an_unknown_decision_word_is_unreadable(self) -> None:
        """A decision word the pipeline does not know is unreadable, not a block."""
        result = merge_to_main.parse_verdict(
            "<verdict>decision: maybe note: unsure</verdict>"
        )

        assert result["decision"] == "unreadable"

    def test_a_pass_is_still_a_pass(self) -> None:
        """The demotion does not touch a verdict that was really read."""
        result = merge_to_main.parse_verdict(
            "<verdict>decision: pass note: ok</verdict>"
        )

        assert result["decision"] == "pass"


class TestAggregationTreatsAnErrorSeparately:
    def test_two_passes_and_an_error_proceed(self) -> None:
        """The quorum is two passes, and the quorum is what decides.

        The third reviewer was never reached, so the ensemble did not
        complete -- but two reviewers did read the change and both
        approved it. An unreachable reviewer is not a veto: it is the
        absence of a third voice, and the rule that two voices are
        enough does not become "two plus one silence".
        """
        verdicts = [
            {"decision": "pass", "note": ""},
            {"decision": "pass", "note": ""},
            {"decision": "error", "note": "the dispatch failed"},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "proceed"

    def test_a_reviewer_objection_outranks_the_quorum(self) -> None:
        """A real objection still stops the merge outright.

        Two passes do not buy a merge the third reviewer refused.
        The `error` verdict cannot veto a quorum, but a `block` can
        stop one: it is a claim about the code, and the rule order
        checks it first.
        """
        verdicts = [
            {"decision": "block", "note": "security"},
            {"decision": "pass", "note": ""},
            {"decision": "pass", "note": ""},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "block"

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

    def test_an_unreadable_reviewer_vetoes_a_quorum(self) -> None:
        """A reviewer whose answer cannot be read is not a missing voice.

        Nobody was asked is different from "a reviewer answered and the
        pipeline cannot tell what it said". The second might have been
        an objection, so a quorum cannot be reached on the strength of
        the reviews that could be read -- which is where this differs
        from the dispatch family's ``error``.
        """
        verdicts = [
            {"decision": "pass", "note": ""},
            {"decision": "pass", "note": ""},
            {"decision": "unreadable", "note": "malformed: two candidates"},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "unreadable"

    def test_a_reviewer_that_ran_unsandboxed_vetoes_a_quorum(self) -> None:
        """An isolation breach is not "nobody was asked".

        The stage-2 review asks each reviewer for an isolated
        worktree. When the pool comes back without one, the reviewer
        ran in the repository's MAIN checkout -- shared with every
        other session -- and its verdict was thrown away. That is not
        a missing voice: it is a review that ran where the isolation
        exists to stop it running, so two passes cannot buy a merge
        over it.
        """
        verdicts = [
            {"decision": "pass", "note": ""},
            {"decision": "pass", "note": ""},
            {
                "decision": "unsafe",
                "note": "the dispatch failed permanently: worktree isolation "
                "was requested but the dispatch ran without an isolated "
                "checkout",
            },
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "unsafe"

    def test_an_unreadable_reviewer_outranks_a_block(self) -> None:
        """A block still outranks an unreadable reply.

        Both stop the merge, but they are different claims: a block is
        an objection, an unreadable reply is an answer the pipeline
        cannot read. The objection is the stronger claim, so it is the
        one the aggregate reports.
        """
        verdicts = [
            {"decision": "block", "note": "the auth path is unsafe"},
            {"decision": "pass", "note": ""},
            {"decision": "unreadable", "note": "malformed: two candidates"},
        ]

        assert merge_to_main.aggregate_verdicts(verdicts) == "block"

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
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A reviewer that was refused once gets another attempt.

        The pool refusing a task says nothing about the code, so the
        dispatch is tried again rather than being recorded as an
        objection.
        """
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", lambda _s: None)
        attempts: dict[str, int] = {}

        def dispatcher(agent: str, _prompt: str) -> str | DispatchFailure:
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
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The budget is wide enough to outlast a saturated window.

        Two attempts against a pool that was refusing for a minute did
        not clear it, so the budget is now wider than the old two.
        """
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", lambda _s: None)
        calls = 0

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            nonlocal calls
            calls += 1
            return _dispatch_failure()

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert merge_to_main.REVIEW_RETRY_ATTEMPTS >= 4
        # An error does not settle the round: nobody was asked, so each
        # reviewer gets every attempt before the round gives up.
        assert calls == 3 * merge_to_main.REVIEW_RETRY_ATTEMPTS

    def test_the_retry_waits_longer_on_each_attempt(
        self,
        monkeypatch: pytest.MonkeyPatch,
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

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            return _dispatch_failure()

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert waits
        assert max(waits) > min(waits)
        assert max(waits) - min(waits) >= merge_to_main.REVIEW_RETRY_BACKOFF_SECONDS

    def test_the_first_retry_waits_exactly_what_the_pool_asked_for(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The pool's advice is not overridden on the first retry.

        It names the moment its window opens, and a caller that waits
        longer than that is ignoring the only information the pool has.
        """
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)
        attempts: dict[str, int] = {}

        def dispatcher(agent: str, _prompt: str) -> str | DispatchFailure:
            attempts[agent] = attempts.get(agent, 0) + 1
            if attempts[agent] == 1:
                return _dispatch_failure(retry_after=30)
            return "<verdict>decision: pass note: ok</verdict>"

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert waits == [30.0, 30.0, 30.0]

    def test_a_large_pool_advice_is_honoured(
        self,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When the pool asks for a long wait, the pipeline takes it."""
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            return _dispatch_failure(retry_after=42)

        merge_to_main.run_review("python-pro", _POOL, "review this diff", dispatcher)

        assert waits
        assert all(wait >= 42 for wait in waits)
