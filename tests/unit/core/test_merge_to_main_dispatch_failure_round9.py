"""The round-nine findings: the dispatch timeout clamp, and stale wording.

One reviewer passed the round-eight change; two found gaps. Both found
the same stale hook docstring, one found a stale docstring in the
outcome type, and one found a real hole: the per-dispatch timeout clamp
had no test, because the stubs that capture the forwarded timeout never
asserted on it. Removing the clamp left every test green while a
dispatch begun near the end of the stage could run for another hour.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mahavishnu.core import merge_to_main

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


class _Clock:
    """A stand-in for the ``time`` module, so the budget arithmetic is exact.

    freezegun, leaking in from another test in this directory, patches
    ``time.monotonic()`` on the real module. Patching the same
    attribute is a race -- whichever patch lands last wins -- and a
    deadline taken from one clock and compared against another is
    nonsense arithmetic. Replacing the module *reference* in the code
    under test cannot be overridden that way.
    """

    def __init__(self, waits: list[float]) -> None:
        self._waits = waits
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self._waits.append(seconds)


class TestTheDispatchTimeoutIsCappedByTheStageBudget:
    def test_a_dispatch_cannot_outlast_the_stage_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The clamp is the only thing binding a dispatch to the budget.

        The stubs that capture the forwarded timeout did not assert on
        it, so removing the clamp left every test green while a dispatch
        begun in the stage's final hour ran up to an hour past the
        deadline.
        """
        from mahavishnu.core.merge_review_dispatcher import REVIEW_DISPATCH_TIMEOUT
        from mahavishnu.core.merge_to_main import _default_dispatcher

        seen: dict[str, Any] = {}

        def fake_dispatch(
            agent: str,
            prompt: str,
            *,
            worktree: dict[str, Any] | None = None,
            timeout: float | None = None,
            cancel: object = None,
            steer_dir: Path | None = None,
        ) -> str:
            seen["timeout"] = timeout
            return "<verdict>decision: pass note: ok</verdict>"

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.dispatch_review", fake_dispatch
        )

        # The clock is shimmed for the same reason as in the budget
        # tests: freezegun, leaking in from another test in this
        # directory, patches ``time.monotonic()``.
        clock = _Clock([])
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time", clock)

        budget = 120.0
        _default_dispatcher(
            "python-pro", "review this", deadline=clock.monotonic() + budget
        )

        forwarded = seen["timeout"]
        assert forwarded is not None
        assert forwarded <= budget
        assert forwarded < REVIEW_DISPATCH_TIMEOUT

    async def test_the_floor_holds_when_the_budget_is_shorter(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The floor is the stage's own minimum useful window.

        A dispatch that cannot be given a meaningful timeout is not
        worth making, so the forwarded timeout is never below it -- and
        the forwarded value is what makes the floor visible. A test with
        a long budget cannot tell: the budget would cap the timeout
        below the floor anyway.
        """
        from mahavishnu.core.merge_to_main import _default_dispatcher

        seen: dict[str, Any] = {}

        def fake_dispatch(
            agent: str,
            prompt: str,
            *,
            worktree: dict[str, Any] | None = None,
            timeout: float | None = None,
            cancel: object = None,
            steer_dir: Path | None = None,
        ) -> str:
            seen["timeout"] = timeout
            return "<verdict>decision: pass note: ok</verdict>"

        monkeypatch.setattr(
            "mahavishnu.core.merge_review_dispatcher.dispatch_review", fake_dispatch
        )
        clock = _Clock([])
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time", clock)

        _default_dispatcher(
            "python-pro", "review this", deadline=clock.monotonic() + 5.0
        )

        assert seen["timeout"] == merge_to_main.REVIEW_MIN_DISPATCH_SECONDS
