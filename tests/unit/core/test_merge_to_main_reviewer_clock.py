"""The reviewer's own clock bounds its retry loop.

One reviewer's retries share a ceiling with its first attempt. Without
it, four attempts against an hour-long dispatch ceiling let a single
reviewer hold the round for four hours, however well the stage deadline
was set.
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from mahavishnu.core import merge_to_main
from mahavishnu.core.merge_to_main import (
    DISPATCH_FAILED_PREFIX,
    DispatchFailure,
    run_review,
)

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class _ThreadSafeClock:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.now = 1000.0

    def monotonic(self) -> float:
        with self._lock:
            return self.now

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def advance(self, seconds: float) -> None:
        with self._lock:
            self.now += seconds


class TestReviewerClockBoundsTheRetryLoop:
    def test_one_reviewer_cannot_outlast_its_own_clock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        clock = _ThreadSafeClock()
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time", clock)

        barrier = threading.Barrier(3)
        calls: dict[str, int] = {}
        calls_lock = threading.Lock()

        def dispatcher(agent: str, prompt: str) -> str | DispatchFailure:
            with calls_lock:
                calls[agent] = calls.get(agent, 0) + 1
                attempt = calls[agent]
            if attempt <= 2:
                index = barrier.wait(timeout=5.0)
                if index == 0:
                    # Two thousand seconds per attempt: two attempts
                    # pass the reviewer's 3600-second ceiling.
                    clock.advance(2000.0)
                return DispatchFailure(
                    note=(
                        f"{DISPATCH_FAILED_PREFIX}[retry_after=1] the pool "
                        "reported status 'rate_limited'"
                    )
                )
            return "<verdict>decision: pass note: ok</verdict>"

        results = run_review("python-pro", ["generalist"], "prompt", dispatcher)

        assert all(count == 2 for count in calls.values())
        assert merge_to_main.aggregate_verdicts(results) == "error"
        assert all(
            record["decision"] == "error"
            and "too little time left" in str(record["note"])
            for record in results
        )

    def test_each_attempt_timeout_is_clamped_to_the_reviewer_clock(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from functools import partial

        from mahavishnu.core.merge_to_main import _default_dispatcher

        clock = _ThreadSafeClock()
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time", clock)
        monkeypatch.setattr(merge_to_main, "REVIEW_REVIEWER_TIMEOUT_SECONDS", 100.0)
        seen: list[float | None] = []
        seen_lock = threading.Lock()

        def fake_dispatch(
            agent: str,
            prompt: str,
            *,
            worktree: dict[str, object] | None = None,
            timeout: float | None = None,
            cancel: object = None,
            steer_dir: Path | None = None,
        ) -> str:
            with seen_lock:
                seen.append(timeout)
            return "<verdict>decision: pass note: ok</verdict>"

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.dispatch_review", fake_dispatch
        )

        run_review(
            "python-pro",
            ["generalist"],
            "prompt",
            partial(_default_dispatcher, deadline=clock.monotonic() + 7200.0),
        )

        assert len(seen) == 3
        assert all(timeout is not None and timeout <= 100.0 for timeout in seen)

    def test_a_late_attempt_gets_only_the_reviewer_clock_that_is_left(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An attempt begun late in the hour is not handed a fresh hour.

        The first attempt runs 700 of the reviewer's 1000 seconds (the
        fake ``dispatch_review`` advances the clock the dispatcher reads)
        and fails retryably. The retry passes the start check, and the
        timeout ``_default_dispatcher`` computes for it -- the real clamp,
        not the start check -- must fit in what is left of the reviewer's
        clock, although the stage deadline is two hours away.
        """
        from functools import partial

        from mahavishnu.core.merge_to_main import _default_dispatcher

        clock = _ThreadSafeClock()
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time", clock)
        monkeypatch.setattr(merge_to_main, "REVIEW_REVIEWER_TIMEOUT_SECONDS", 1000.0)
        timeouts: dict[str, list[float]] = {}
        lock = threading.Lock()

        def fake_dispatch(
            agent: str,
            prompt: str,
            *,
            worktree: dict[str, object] | None = None,
            timeout: float,
            cancel: object = None,
            steer_dir: Path | None = None,
        ) -> str | DispatchFailure:
            with lock:
                seen = timeouts.setdefault(agent, [])
                seen.append(timeout)
                first = len(seen) == 1
            if agent == "python-pro" and first:
                clock.advance(700.0)
                return DispatchFailure(
                    note=(
                        f"{DISPATCH_FAILED_PREFIX}[retry_after=1] the pool "
                        "reported status 'rate_limited'"
                    )
                )
            return "<verdict>decision: pass note: ok</verdict>"

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.dispatch_review", fake_dispatch
        )

        run_review(
            "python-pro",
            ["generalist"],
            "prompt",
            partial(_default_dispatcher, deadline=clock.monotonic() + 7200.0),
        )

        first, retry = timeouts["python-pro"]
        assert first <= 1000.0
        # 700 s spent, plus the backoff: at most 300 s of the clock is left.
        assert retry <= 300.0
        assert retry >= merge_to_main.REVIEW_MIN_DISPATCH_SECONDS

    def test_the_reviewer_clock_is_one_hour(self) -> None:
        assert merge_to_main.REVIEW_REVIEWER_TIMEOUT_SECONDS == 3600.0
