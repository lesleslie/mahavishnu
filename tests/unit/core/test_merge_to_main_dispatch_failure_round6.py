"""The round-six findings: the MCP surface, the cap, and the spacing.

Three reviewers found the same three gaps in the ``error`` verdict work:
the new exit code was not registered on the MCP tool, the retry's
backoff was applied before the cap check so the pool's advice was
inflated past a limit it never gave, and a refusal that carried no
advice got no window at all on the later attempts.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mahavishnu.core import merge_to_main
from mahavishnu.core.merge_to_main import (
    DISPATCH_FAILED_PREFIX,
    EXIT_REVIEW_UNAVAILABLE,
    MAX_RETRY_WAIT_SECONDS,
    REVIEW_RETRY_ATTEMPTS,
    REVIEW_RETRY_BACKOFF_SECONDS,
    DispatchFailure,
    run_review,
)
from mahavishnu.mcp.tools import merge_tools

if TYPE_CHECKING:
    import pytest

_POOL = ["performance-review-specialist"]


def _dispatch_failure(
    prefix: str = DISPATCH_FAILED_PREFIX, retry_after: str = ""
) -> DispatchFailure:
    """The dispatcher's failure value for a refused task."""
    marker = f"[retry_after={retry_after}] " if retry_after else ""
    return DispatchFailure(
        note=f"{prefix}{marker}the pool reported status 'rate_limited'"
    )


class TestTheExitCodeIsKnownToTheMcpSurface:
    def test_the_mcp_tool_maps_the_unavailable_review_to_the_review_stage(
        self,
    ) -> None:
        """The MCP merge tool must know the pipeline's exit codes.

        An exit code the tool does not recognise takes its
        "not one of the pipeline's own codes" branch, which reports
        every stage as completed and the failing stage as unknown --
        for exactly the case this exit code exists to make legible.
        """
        assert merge_tools._EXIT_TO_FAILED_STAGE[EXIT_REVIEW_UNAVAILABLE] == "review"


class TestTheCapIsJudgedAgainstThePoolsAdvice:
    def test_advice_inside_the_cap_is_not_inflated_past_it(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """The cap governs what the pool asked for, not what we added.

        The backoff is this pipeline's own term. Adding it before the
        cap check applied a limit to a number the pool never gave: an
        advice of 118 seconds inflated to 123 tripped the 120-second
        cap, and the widened attempt budget collapsed back to two
        dispatches.
        """
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            return _dispatch_failure(retry_after=str(MAX_RETRY_WAIT_SECONDS - 2))

        run_review("python-pro", _POOL, "prompt", dispatcher)

        # The first retry waits exactly what the pool asked for.
        assert waits
        assert waits[0] == MAX_RETRY_WAIT_SECONDS - 2
        # And the budget was not collapsed: every reviewer got every
        # attempt, so each of the three slept once per retry.
        assert len(waits) == 3 * (REVIEW_RETRY_ATTEMPTS - 1)
        # And the pipeline never attributed a figure to the pool that
        # the pool did not give.
        reported = capsys.readouterr().err
        assert "come back in 123s" not in reported

    def test_advice_beyond_the_cap_still_stops_the_merge(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """An advice the pipeline will not take still stops it.

        The message names the figure the pool gave, not a figure this
        pipeline added to it.
        """
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            return _dispatch_failure(retry_after="99999")

        run_review("python-pro", _POOL, "prompt", dispatcher)

        assert waits == []
        reported = capsys.readouterr().err
        assert "come back in 99999s" in reported


class TestARefusalWithNoAdviceStillGetsAWindow:
    def test_the_later_attempts_are_spaced_even_without_advice(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refusal with no advice gets no wait on the first retry.

        That is the existing contract, and it is right: the pool did
        not say it was saturated. But the wider attempt budget targets
        this case, and the later attempts were firing back to back
        with no window at all.
        """
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            return _dispatch_failure()

        run_review("python-pro", _POOL, "prompt", dispatcher)

        assert waits
        # The backoff term is zero on the first retry, so a refusal
        # with no advice adds no wait there...
        assert min(waits) >= REVIEW_RETRY_BACKOFF_SECONDS
        # ...and every later attempt is spaced from the one before it.
        # The first attempt waits nothing, so each reviewer sleeps once
        # per retry after that.
        assert len([wait for wait in waits if wait > 0]) == 3 * (
            REVIEW_RETRY_ATTEMPTS - 2
        )


class TestTheStageIsBounded:
    def test_the_stage_deadline_stops_the_retries(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The ensemble's wall clock is bounded, not just its attempts.

        Four attempts against a one-hour dispatch timeout is four hours
        of merge before the pipeline gives up. The stage carries its own
        deadline, and the retries stop when it passes.
        """
        waits: list[float] = []
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time.sleep", waits.append)

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            return _dispatch_failure()

        # A deadline already in the past: no attempt may be made.
        results = run_review(
            "python-pro",
            _POOL,
            "prompt",
            dispatcher,
            deadline=0.0,
        )

        assert all(r["decision"] == "error" for r in results)
        assert waits == []
        # The note says the budget ran out. The empty parse would have
        # claimed that a reviewer replied and said nothing, which is a
        # cause the operator never had.
        assert all("too little time left" in r["note"] for r in results)

    def test_the_stage_budget_bounds_the_total(self) -> None:
        """The stage's budget is the old worst case, not twice it.

        The wider attempt budget exists for the failures that come back
        in seconds -- a saturated pool refuses a task immediately. The
        slow failure, the one that hangs until the dispatch timeout, is
        what the stage deadline is for.
        """
        assert merge_to_main.REVIEW_STAGE_TIMEOUT_SECONDS <= 2 * 3600
