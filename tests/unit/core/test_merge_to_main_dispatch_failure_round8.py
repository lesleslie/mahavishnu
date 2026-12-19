"""The round-eight findings: the stage budget, and the tool's own contract.

Three reviewers read the round-seven change. Two passed it and one
found three gaps, all of them places where the new contract was not
reached: the retry's backoff could carry past the stage's budget, a
dispatch could be made with a second left on the clock, and the MCP
tool's own docstring -- the surface a client reads -- still enumerated
the pipeline's exit codes as 1-5.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from mahavishnu.core import merge_to_main
from mahavishnu.core.merge_to_main import (
    DISPATCH_FAILED_PREFIX,
    DispatchFailure,
    run_review,
)
from mahavishnu.mcp.tools import merge_tools

if TYPE_CHECKING:
    import pytest

_POOL = ["performance-review-specialist"]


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


def _dispatch_failure(retry_after: str = "30") -> DispatchFailure:
    """The dispatcher's failure value for a refused task."""
    return DispatchFailure(
        note=(
            f"{DISPATCH_FAILED_PREFIX}[retry_after={retry_after}] the pool "
            "reported status 'rate_limited'"
        )
    )


class TestTheRetryRespectsTheStageBudget:
    def test_the_backoff_never_carries_past_the_budget(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A wait that outlasts the stage's budget spends it on waiting.

        The budget is there to bound the merge. A backoff that sleeps
        past it hands the time to the clock instead of to the review.

        The clock is faked: the test is about arithmetic, and
        freezegun, leaking in from another test in this directory,
        patches ``time.monotonic()`` -- so a deadline taken from the
        real clock and compared against a frozen one is nonsense.
        """
        waits: list[float] = []
        clock = _Clock(waits)
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time", clock)

        def dispatcher(_agent: str, _prompt: str) -> str | DispatchFailure:
            return _dispatch_failure(retry_after="100")

        run_review(
            "python-pro",
            _POOL,
            "prompt",
            dispatcher,
            deadline=clock.monotonic() + 30.0,
        )

        assert waits
        # The sleep leaves the minimum dispatch window behind, so the
        # dispatch it was waiting for can still be made.
        assert max(waits) <= 30.0 - merge_to_main.REVIEW_MIN_DISPATCH_SECONDS
        assert max(waits) < 100.0

    def test_no_dispatch_is_made_when_the_budget_is_almost_spent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A dispatch with a second left cannot succeed, and it costs a slot.

        It would spend a pool slot and an isolated worktree to fail
        against a window that has already closed.
        """
        calls: list[str] = []
        clock = _Clock([])
        monkeypatch.setattr("mahavishnu.core.merge_to_main.time", clock)

        def dispatcher(agent: str, _prompt: str) -> str:
            calls.append(agent)
            return "<verdict>decision: pass note: ok</verdict>"

        results = run_review(
            "python-pro",
            _POOL,
            "prompt",
            dispatcher,
            deadline=clock.monotonic() + merge_to_main.REVIEW_MIN_DISPATCH_SECONDS / 2,
        )

        assert calls == []
        assert all(r["decision"] == "error" for r in results)
        assert all("too little time left" in r["note"] for r in results)


class TestTheToolStatesItsOwnContract:
    async def test_the_tool_docstring_names_the_unavailable_review_code(
        self,
    ) -> None:
        """The tool's own docstring must state the exit codes it can return.

        It is the contract a reader of the tool is given, and it used to
        enumerate the pipeline's exit codes as 1-5 -- telling the reader
        that code 6 was not one of the pipeline's own.

        The full docstring is read through ``fn``: the ``description``
        FastMCP hands a client is the docstring's summary only, so the
        section that states the return shape is not in it.
        """
        from fastmcp import FastMCP

        mcp = FastMCP("probe")
        merge_tools.register_merge_tools(mcp)

        # The public lookup, not the private registry: the tool's
        # docstring is the contract, and ``get_tool`` is the spelling
        # that is not pinned to this FastMCP version's internals.
        tool = await mcp.get_tool("mahavishnu_merge_to_main")
        docstrings = [getattr(getattr(tool, "fn", None), "__doc__", "") or ""]

        assert docstrings
        assert any("1-6" in d for d in docstrings)
        assert any("6 review unavailable" in d for d in docstrings)


def test_the_minimum_dispatch_window_is_worth_a_dispatch() -> None:
    """The floor has to cover the fastest useful dispatch.

    A pool that refuses a task answers in about three seconds, so a
    floor below that would refuse a retry that could have worked.
    """
    assert merge_to_main.REVIEW_MIN_DISPATCH_SECONDS >= 5.0
