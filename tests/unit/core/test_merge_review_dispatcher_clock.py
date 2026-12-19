"""The review prompt tells the reviewer to watch its own clock.

The pipeline cannot stop a reviewer mid-review or deliver a message to
it; the only clock it can check is the one in its own shell. The prompt
therefore asks it to read the time now, re-check it every few minutes,
and write a verdict with what it has well before the dispatch ceiling.
"""

from __future__ import annotations

from pathlib import Path

from mahavishnu.core.merge_review_dispatcher import (
    REVIEW_CLOCK_CHECK_MINUTES,
    REVIEW_DISPATCH_TIMEOUT,
    REVIEW_VERDICT_STOP_MINUTES,
    build_review_prompt,
)


class TestThePromptTellsTheReviewerToWatchItsClock:
    def test_the_clock_check_interval_and_stop_are_stated(self) -> None:
        assert REVIEW_CLOCK_CHECK_MINUTES == 5
        assert REVIEW_VERDICT_STOP_MINUTES == 40
        assert REVIEW_VERDICT_STOP_MINUTES < REVIEW_DISPATCH_TIMEOUT / 60

        prompt = build_review_prompt("feature", "main", Path("/tmp/worktree"))

        assert "date +%s" in prompt
        assert f"Every {REVIEW_CLOCK_CHECK_MINUTES} minutes" in prompt
        assert f"more than {REVIEW_VERDICT_STOP_MINUTES} minutes" in prompt
        assert "stop reading and write your verdict" in prompt
