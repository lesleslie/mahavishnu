"""Tests for mahavishnu.core.merge_to_main — orchestration of the trunk-based
agent-review workflow (REQ-004, REQ-013, REQ-014).
"""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import shutil
import subprocess
import threading
from typing import TYPE_CHECKING, Any

import pytest

from mahavishnu.core import merge_review_dispatcher
from mahavishnu.core.gate_format_drift import DriftFinding, DriftScanResult
from mahavishnu.core.merge_to_main import (
    _CODE_QUALITY_AGENT,
    AGENT_POOL,
    CRACKERJACK_INVOCATION,
    DECISION_NOT_AWAITED,
    DECISION_TIMEOUT,
    DISPATCH_FAILED_PERMANENT_PREFIX,
    DISPATCH_FAILED_PREFIX,
    EXIT_CLEANUP_FAILURE,
    EXIT_CRACKERJACK_FAILURE,
    EXIT_FORMATTER_DRIFT,
    EXIT_OK,
    EXIT_REBASE_CONFLICT,
    EXIT_REVIEW_FAILURE,
    EXIT_REVIEW_UNAVAILABLE,
    MAX_NOTE_LENGTH,
    REASON_NOTE_LIMIT,
    REVIEW_STATE_SCHEMA_VERSION,
    REVIEW_STATE_SWEEP_LIST_KEY,
    DispatchFailure,
    _check_pending_commit_eligibility,
    _check_sibling_worktree_state,
    _find_main_checkout_path,
    _focused_reviewers,
    _generalist_of,
    _head_attachment,
    _list_repo_worktrees,
    _normalise_focused_reviewers,
    _parse_worktree_paths,
    _resolve_base,
    _resolve_local_branch,
    _review_state_is_reusable,
    _ReviewAttempt,
    _run_consolidation_gate,
    _run_crackerjack_stage,
    _run_formatter_drift_preflight,
    _run_review_stage,
    _write_sticky_failure_marker,
    aggregate_verdicts,
    parse_verdict,
    read_review_generalist,
    read_review_state,
    record_review_round,
    record_review_sweep_list,
    run_crackerjack_gate,
    run_pipeline,
    run_pipeline_detailed,
    run_review,
    run_squash_merge,
    select_generalist,
    write_review_state,
)
from mahavishnu.core.worktree_prune_merged import find_merged_worktrees

if TYPE_CHECKING:
    from types import ModuleType

#: The note the dispatcher puts on a dispatch that failed for a reason
#: that may pass (the pool refused the task's shape).
_DISPATCH_FAILED_NOTE: str = (
    f"{DISPATCH_FAILED_PREFIX}the pool refused the task's shape"
)

#: The note the dispatcher puts on the isolation breach: a reviewer ran
#: in the shared checkout, so its verdict was thrown away.
_ISOLATION_BREACH_NOTE: str = (
    f"{DISPATCH_FAILED_PREFIX}the reviewer ran outside its isolated worktree"
)


def test_review_state_round_trip(tmp_path: Path) -> None:
    """write_review_state then read_review_state returns equivalent dict."""
    state = {
        "schema_version": REVIEW_STATE_SCHEMA_VERSION,
        "ephemeral_branch": "fix-ty",
        "base": "origin/main",
        "pre_rebase_base_sha": "b116d395",
        "stages_completed": ["stage_1_worktree", "stage_2_review"],
        "current_stage": "stage_3_gate",
        "stage_failed": None,
        "reviewers_invoked": [
            {
                "agent": "python-pro",
                "verdict": "pass",
                "timestamp": "2026-10-03T15:32:11Z",
            }
        ],
        "audit_log_path": None,
        "session_buddy_reflection_id": None,
    }
    write_review_state(tmp_path, state)
    loaded = read_review_state(tmp_path)
    assert loaded == state


def test_read_review_state_corrupt_json_returns_none(tmp_path: Path) -> None:
    """Corrupt JSON falls back to None (spec REQ-014 graceful handling)."""
    (tmp_path / ".review-state.json").write_text("not valid json {{{")
    assert read_review_state(tmp_path) is None


def test_read_review_state_missing_returns_none(tmp_path: Path) -> None:
    """Missing file returns None."""
    assert read_review_state(tmp_path) is None


def test_parse_verdict_pass_block() -> None:
    """Well-formed <verdict>decision: pass</verdict> returns decision='pass'."""
    response = (
        "Reviewed the diff; no issues found.\n"
        "<verdict>\n"
        "  decision: pass\n"
        "  note: Looks correct, types check out.\n"
        "</verdict>\n"
    )
    result = parse_verdict(response)
    assert result["decision"] == "pass"
    assert "Looks correct" in result["note"]


def test_parse_verdict_block_decision() -> None:
    """Well-formed block decision returns decision='block' (not a parse error)."""
    response = (
        "<verdict>\n"
        "  decision: block\n"
        "  note: Security vulnerability in auth path.\n"
        "</verdict>\n"
    )
    result = parse_verdict(response)
    assert result["decision"] == "block"
    assert "Security" in result["note"]


def test_parse_verdict_missing_block_returns_unreadable() -> None:
    """Missing <verdict> block is unreadable: the answer is unknown.

    It used to be a ``block``, which said a reviewer rejected the
    change when nobody was asked. It is not the dispatch family's
    ``error`` either: a reviewer DID answer, and the pipeline cannot
    tell whether it objected -- so this one vetoes, where the error
    family does not.
    """
    response = "No verdict marker here, just prose with no closing tag."
    result = parse_verdict(response)
    assert result["decision"] == "unreadable"
    assert "malformed" in result["note"].lower()


def test_parse_verdict_invalid_decision_returns_unreadable() -> None:
    """A decision word the pipeline does not know is unreadable, not a block.

    The reviewer answered, but not in a way that can be read as an
    answer. That is the ``unreadable`` verdict: not a rejection nobody
    made, and not the dispatch family's ``error`` either -- nobody was
    asked is not what happened here.
    """
    response = "<verdict>\n  decision: maybe\n  note: not sure\n</verdict>\n"
    result = parse_verdict(response)
    assert result["decision"] == "unreadable"
    assert "malformed" in result["note"].lower()


def test_parse_verdict_needs_adjustment() -> None:
    text = (
        "<verdict>\n"
        "  decision: needs_adjustment\n"
        "  note: missing type hints on public functions\n"
        "</verdict>\n"
    )
    assert parse_verdict(text) == {
        "decision": "needs_adjustment",
        "note": "missing type hints on public functions",
    }


def test_run_review_three_agents_in_dispatch_order() -> None:
    """run_review dispatches to domain + code-quality + the generalist in order.

    Each agent's response is parsed via parse_verdict. The generalist is
    the next entry in the pool after the one used last, so the recorded
    last generalist is passed in here for determinism.
    """
    domain = "python-pro"
    pool = ["performance-review-specialist", "test-coverage-review-specialist"]

    canned = {
        domain: "<verdict>decision: pass note: looks good</verdict>",
        _CODE_QUALITY_AGENT: "<verdict>decision: needs_adjustment note: lint</verdict>",
        pool[1]: "<verdict>decision: pass note: ok</verdict>",
    }
    calls: list[tuple[str, str]] = []

    def dispatcher(agent: str, prompt: str) -> str:
        calls.append((agent, prompt))
        return canned[agent]

    results = run_review(
        domain, pool, "review this diff", dispatcher, last_generalist=pool[0]
    )

    # The three dispatches now run concurrently, so the order in which
    # they *start* is not defined. The results are still in dispatch
    # order -- that is the contract the caller aggregates on.
    assert sorted(agent for agent, _ in calls) == sorted(
        [domain, _CODE_QUALITY_AGENT, pool[1]]
    )
    assert all(prompt == "review this diff" for _, prompt in calls)
    # Each verdict carries the wall-clock seconds its dispatch took, so
    # the concurrency win is measurable rather than asserted.
    assert [r["agent"] for r in results] == [
        domain,
        _CODE_QUALITY_AGENT,
        pool[1],
    ]
    assert [r["decision"] for r in results] == [
        "pass",
        "needs_adjustment",
        "pass",
    ]
    assert [r["note"] for r in results] == ["looks good", "lint", "ok"]
    assert all(float(r["elapsed_s"]) >= 0.0 for r in results)
    assert len(AGENT_POOL) == 7
    # The spec allows _CODE_QUALITY_AGENT to overlap with AGENT_POOL; we don't
    # assert membership either way, but we do confirm the pool is the documented size.


def test_run_review_dispatches_the_three_reviewers_concurrently() -> None:
    """The three reviews overlap in time rather than running one after another.

    The ensemble is three I/O-bound MCP round trips to a worker pool.
    Dispatching them sequentially paid the slowest reviewer's latency
    three times over; a barrier only releases if all three are in flight
    at the same moment, so a sequential implementation times out here.
    """
    # The barrier is generous on purpose: the dispatches are MCP round
    # trips, not instant calls, and a tight timeout turns a slow start
    # into an opaque BrokenBarrierError.
    barrier = threading.Barrier(3, timeout=30.0)

    def dispatcher(agent: str, prompt: str) -> str:
        barrier.wait()
        return "<verdict>decision: pass note: ok</verdict>"

    results = run_review(
        "python-pro",
        ["performance-review-specialist"],
        "review this diff",
        dispatcher,
        attempts=1,
    )

    assert [r["decision"] for r in results] == ["pass", "pass", "pass"]


def test_run_review_pairs_each_verdict_with_its_own_agent() -> None:
    """A verdict is never attributed to the wrong reviewer.

    The three reviews finish in whatever order they finish in, so the
    pairing of decision to agent has to survive the collection. Each
    reviewer reports its own name, and each name must come back with
    its own verdict.
    """

    def dispatcher(agent: str, prompt: str) -> str:
        return f"<verdict>decision: pass note: {agent}</verdict>"

    results = run_review(
        "alpha",
        ["beta"],
        "review this diff",
        dispatcher,
        attempts=1,
    )

    assert [r["agent"] for r in results] == ["alpha", _CODE_QUALITY_AGENT, "beta"]
    assert [r["note"] for r in results] == ["alpha", _CODE_QUALITY_AGENT, "beta"]


def test_run_review_propagates_a_dispatcher_exception() -> None:
    """A dispatcher that raises surfaces the exception.

    The fail-loud path is the verdict contract: a dispatch that cannot
    be read comes back as an unparsable verdict, which blocks. An
    exception that escaped the dispatcher entirely must not be turned
    into a silent pass.
    """

    def dispatcher(agent: str, prompt: str) -> str:
        raise RuntimeError("dispatch exploded")

    with pytest.raises(RuntimeError, match="dispatch exploded"):
        run_review(
            "alpha",
            ["beta"],
            "review this diff",
            dispatcher,
            attempts=1,
        )


def _second_copy_of_the_pipeline_module() -> ModuleType:
    """A second module object for ``merge_to_main``, as ``python -m`` makes.

    ``python -m mahavishnu.core.merge_to_main`` runs the file as
    ``__main__`` and leaves the dotted name unregistered, so the
    dispatcher's ``from . import merge_to_main`` imports the module a
    second time, under its dotted name. Two module objects, and two
    ``DispatchFailure`` classes that are not each other's instances.

    The copy is made from the same source file, so it runs the same
    code; only the module identity differs.
    """
    spec = importlib.util.find_spec("mahavishnu.core.merge_to_main")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_run_review_survives_a_failure_reported_by_another_module_copy() -> None:
    """A dispatch failure is recorded, not parsed as a reviewer's answer.

    The pipeline and the dispatcher can hold different copies of the
    module that defines the failure, so the failure the dispatcher
    raises is not an instance of the pipeline's own class. The guard
    has to recognise it anyway: the failure is recorded as the error
    decision with its note, and the review returns -- instead of the
    pipeline dying on a verdict parser that was handed a failure
    instead of a reviewer's answer.
    """
    pipeline = _second_copy_of_the_pipeline_module()
    failure_class = merge_review_dispatcher.merge_to_main.DispatchFailure
    # The precondition of this test: the two copies disagree about the
    # class. If they did not, the failure would be recognised by the
    # class check alone and this test would prove nothing.
    assert failure_class is not pipeline.DispatchFailure

    def dispatcher(agent: str, prompt: str) -> str | DispatchFailure:
        # The class the DISPATCHER holds, which is the class that
        # reaches the guard in production.
        return failure_class(note=_DISPATCH_FAILED_NOTE)

    results = pipeline.run_review(
        "alpha",
        ["beta"],
        "review this diff",
        dispatcher,
        attempts=1,
    )

    assert [r["decision"] for r in results] == ["error", "error", "error"]
    assert [r["note"] for r in results] == [_DISPATCH_FAILED_NOTE] * 3


def test_run_review_keeps_a_vetoing_failure_vetoing_across_module_copies() -> None:
    """The isolation breach still vetoes, whichever copy reported it.

    A failure that vetoes is the reviewer running in the shared
    checkout: the review DID happen, where the isolation exists
    precisely to stop it happening. It must map to the unsafe decision
    and it must still block, whoever raised it.
    """
    pipeline = _second_copy_of_the_pipeline_module()
    failure_class = merge_review_dispatcher.merge_to_main.DispatchFailure
    assert failure_class is not pipeline.DispatchFailure

    def dispatcher(agent: str, prompt: str) -> str | DispatchFailure:
        return failure_class(note=_ISOLATION_BREACH_NOTE, veto=True)

    results = pipeline.run_review(
        "alpha",
        ["beta"],
        "review this diff",
        dispatcher,
        attempts=1,
    )

    # An ``unsafe`` reply does not settle the round -- only a ``block``
    # does, because a pending reviewer could still return the block that
    # outranks it -- so every reviewer is awaited and none is recorded as
    # ``not_awaited``, however the three threads are scheduled.
    assert [r["decision"] for r in results] == ["unsafe", "unsafe", "unsafe"]
    assert [r["note"] for r in results] == [_ISOLATION_BREACH_NOTE] * 3
    assert not any(r["decision"] == DECISION_NOT_AWAITED for r in results)
    assert aggregate_verdicts(results) == "unsafe"


@pytest.mark.req(["REQ-REVECON-002"])
def test_run_review_selects_the_next_entry_after_the_recorded_generalist() -> None:
    """The generalist advances by one entry in the pool — it is not rolled.

    The rotation is deterministic: the same pool and the same recorded
    generalist always select the same agent, so the choice that carries
    the review's cost is attributable to a named agent.
    """
    pool = ["alpha", "beta", "gamma"]

    def dispatcher(agent: str, prompt: str) -> str:
        return "<verdict>decision: pass note: ok</verdict>"

    advanced = run_review(
        "python-pro",
        pool,
        "review this diff",
        dispatcher,
        attempts=1,
        last_generalist="alpha",
    )
    assert advanced[2]["agent"] == "beta"

    # The rotation wraps around the end of the pool.
    wrapped = run_review(
        "python-pro",
        pool,
        "review this diff",
        dispatcher,
        attempts=1,
        last_generalist="gamma",
    )
    assert wrapped[2]["agent"] == "alpha"


def test_run_review_with_a_one_entry_pool_selects_that_entry() -> None:
    """A caller can still pin the generalist by pinning the pool.

    The rotation of a single entry is that entry, so a one-entry pool
    still selects it — even when the recorded generalist names somebody
    else entirely.
    """
    dispatched: list[str] = []

    def dispatcher(agent: str, prompt: str) -> str:
        dispatched.append(agent)
        return "<verdict>decision: pass note: ok</verdict>"

    results = run_review(
        "python-pro",
        ["pinned-specialist"],
        "review this diff",
        dispatcher,
        attempts=1,
        last_generalist="some-other-specialist",
    )
    assert [r["agent"] for r in results] == [
        "python-pro",
        _CODE_QUALITY_AGENT,
        "pinned-specialist",
    ]
    assert "pinned-specialist" in dispatched


@pytest.mark.req(["REQ-REVECON-002"])
def test_select_generalist_advances_by_one_and_wraps(tmp_path: Path) -> None:
    """Two consecutive selections advance by one entry and wrap around.

    The state is the worktree's review state: each round reads the
    generalist the last round recorded and writes its own, so the
    rotation advances rather than sticking.
    """
    pool = ["alpha", "beta", "gamma"]

    def one_round() -> str:
        """A round: read the recorded generalist, select, record."""
        selected = select_generalist(pool, read_review_generalist(tmp_path))
        record_review_round(
            tmp_path,
            generalist=selected,
            ephemeral_branch="feat/x",
            base="main",
            current_stage="stage_2_review",
            reviewers_invoked=[],
        )
        return selected

    # Nothing recorded yet: the rotation starts at the head of the pool.
    assert one_round() == "alpha"
    # Each round advances by one entry...
    assert one_round() == "beta"
    assert one_round() == "gamma"
    # ...and advancing off the last entry lands on the first.
    assert one_round() == "alpha"
    # The state advanced with it rather than sticking on one entry.
    assert read_review_generalist(tmp_path) == "alpha"


@pytest.mark.req(["REQ-REVECON-002"])
def test_select_generalist_with_an_unknown_last_starts_at_the_head() -> None:
    """A recorded generalist that is not in the pool does not guess.

    The pool can change under the state, and a caller can pin a pool
    of its own. Either way the rotation starts at the head of the pool
    instead of picking something arbitrary.
    """
    pool = ["alpha", "beta"]
    assert select_generalist(pool, None) == "alpha"
    assert select_generalist(pool, "not-in-the-pool") == "alpha"
    assert select_generalist(pool, "alpha") == "beta"
    assert select_generalist(pool, "beta") == "alpha"


@pytest.mark.req(["REQ-REVECON-002"])
def test_select_generalist_rejects_an_empty_pool() -> None:
    """An empty pool is a programming error, and it says so."""
    with pytest.raises(ValueError, match="empty"):
        select_generalist([], None)


@pytest.mark.req(["REQ-REVECON-002"])
def test_the_review_state_records_the_generalist_the_round_used(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The generalist that ran is on the record, in the review state.

    This is the production path: the real ``run_review``, the real
    rotation and the real review-state write. Only the dispatch and
    the stages after stage 2 are stubbed, so this test also proves the
    production call site exists and is exercised.

    ``no_cleanup=True`` because the claim is about what the ROUND
    recorded. Stage 6 takes the review state off the worktree before
    ``prune-merged`` classifies it (see
    ``_clear_review_state_for_cleanup``), so a run that reaches stage 6
    leaves no state behind to read; what stage 6 does with the files is
    covered by
    ``test_a_reviewed_worktree_is_still_a_prune_candidate_after_stage_2``.
    """
    dispatched: list[str] = []

    def fake_dispatcher(agent: str, prompt: str, **kwargs: Any) -> str:
        dispatched.append(agent)
        return "<verdict>decision: pass note: ok</verdict>"

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", fake_dispatcher
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: tmp_path,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.build_review_prompt",
        lambda *args, **kwargs: "review this diff",
    )
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[], stub_run_review=False)

    rc = run_pipeline(tmp_path, branch="feat-test", base="main", no_cleanup=True)
    assert rc == EXIT_OK

    # The generalist that ran is the one on the record.
    assert AGENT_POOL[0] in dispatched
    assert read_review_generalist(tmp_path) == AGENT_POOL[0]

    # Round 1 recorded a passing review; the unchanged-tree skip would
    # reuse it on round 2, so move the verdict off a pass to keep this
    # test on the generalist rotation (the reuse path has its own tests).
    state = read_review_state(tmp_path)
    assert state is not None
    assert state["verdict"] == "proceed"
    state["verdict"] = "iterate"
    write_review_state(tmp_path, state)

    # The next round on this worktree advances to the next entry of the
    # pool instead of picking the same generalist again.
    dispatched.clear()
    rc = run_pipeline(tmp_path, branch="feat-test", base="main", no_cleanup=True)
    assert rc == EXIT_OK
    assert AGENT_POOL[1] in dispatched
    assert read_review_generalist(tmp_path) == AGENT_POOL[1]


def _review_stage_stubs(monkeypatch: pytest.MonkeyPatch, repo_root: Path) -> None:
    """Stub only what stage 2 needs to dispatch: pool, prompt, repo, dispatcher.

    Everything the review round itself does — ``run_review``, the
    rotation, the review-state write — stays real.
    """
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: repo_root,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.build_review_prompt",
        lambda *args, **kwargs: "review this diff",
    )


def test_a_reviewed_worktree_is_still_a_prune_candidate_after_stage_2(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Stage 6 still finds the worktree the pipeline has just reviewed.

    ``record_review_round`` puts untracked files in the worktree root,
    and ``prune-merged``'s dirty guard runs ``git status --short``,
    which counts untracked files. So a worktree the pipeline had just
    reviewed read as ``dirty``, ``_prune_candidate_for`` dropped it,
    the CLI's ``--path`` branch exited 1, and every reviewed merge
    ended at ``EXIT_CLEANUP_FAILURE`` with the worktree and its
    ephemeral branch still on disk.

    This runs the REAL pipeline through stage 2 against a REAL
    repository and a REAL worktree, and then the REAL classification
    ``_run_cleanup`` delegates to — ``find_merged_worktrees`` with
    ``include_dirty=False`` and ``only_path``, which is what
    ``mahavishnu worktree prune-merged --path`` runs. Only the
    reviewer's dispatch, the stages after stage 2, and the subprocess
    that shells out to the CLI are stubbed; the classifier is not.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _make_branch(repo, "feat-x", "wip: one")
    # The branch is checked out in `repo`; a worktree can only hold it
    # once the main checkout is off it. The real pipeline's stage 4
    # checks out the base to land the squash, and the pre-landing
    # `_squash_merge` used to do it here.
    _git(repo, "checkout", "main")
    worktree = tmp_path / "wt"
    _git(repo, "worktree", "add", str(worktree), "feat-x")

    def fake_dispatcher(agent: str, prompt: str, **kwargs: Any) -> str:
        return "<verdict>decision: pass note: ok</verdict>"

    seen: dict[str, Any] = {}

    def classify(worktree_root: Path) -> tuple[int, str]:
        """What ``_run_cleanup`` asks the CLI, answered by the classifier."""
        seen["status"] = subprocess.run(
            ["git", "status", "--short"],
            cwd=worktree_root,
            capture_output=True,
            text=True,
            check=False,
        ).stdout
        seen["state_exists"] = (worktree_root / ".review-state.json").exists()
        candidates = asyncio.run(
            find_merged_worktrees(
                repo,
                main_branch="main",
                include_dirty=False,
                only_path=worktree_root,
            )
        )
        seen["candidates"] = [str(c.worktree_path) for c in candidates]
        if candidates:
            return (0, "")
        reason = (
            f"No removal candidate for {worktree_root}: it still exists, but "
            "the classifier did not mark it as a merged, clean worktree."
        )
        return (1, reason)

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", fake_dispatcher
    )
    _review_stage_stubs(monkeypatch, repo)
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[], stub_run_review=False)

    def fake_squash_merge(
        worktree_root: Path, base: str, branch: str
    ) -> tuple[int, str]:
        """Land the squash the way stage 4 would, so the classifier sees it.

        The shared stub is a no-op, and this test needs the merge to
        have happened for stage 6's classifier to find the worktree.
        """
        _squash_merge(repo, branch, base)
        return (0, "")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_squash_merge",
        fake_squash_merge,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: repo,
    )
    monkeypatch.setattr("mahavishnu.core.merge_to_main._run_cleanup", classify)

    rc = run_pipeline(worktree, branch="feat-x", base="main")

    assert rc == EXIT_OK, (
        "stage 6 must still remove a reviewed worktree; exit 5 here means "
        "the review state made prune-merged read it as dirty"
    )
    # The state was taken off before the classification, and the
    # worktree is clean because of it — not because nothing was written.
    assert seen["state_exists"] is False
    assert seen["status"] == ""
    assert seen["candidates"] == [str(worktree.resolve())]


@pytest.mark.req(["REQ-REVECON-002"])
def test_a_round_that_raises_still_advances_the_rotation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A round whose dispatcher raised still leaves the cursor advanced.

    ``run_review`` re-raises a dispatcher's exception before it returns
    the records, so a record written only from those records is never
    written on this path. The generalist was still selected and
    dispatched — the pool slot and the isolated worktree were spent —
    and without this the next round on the worktree would read the
    PREVIOUS round's generalist and select the same one again.
    """
    _review_stage_stubs(monkeypatch, tmp_path)
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[], stub_run_review=False)

    def exploding_dispatcher(agent: str, prompt: str, **kwargs: Any) -> str:
        raise RuntimeError("dispatch exploded")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", exploding_dispatcher
    )
    with pytest.raises(RuntimeError, match="dispatch exploded"):
        run_pipeline(tmp_path, branch="feat-test", base="main")

    # The round that raised is on the record: it selected the head of
    # the pool, so that is what the state names.
    assert read_review_generalist(tmp_path) == AGENT_POOL[0]

    # The next round advances past it rather than selecting it again.
    dispatched: list[str] = []

    def passing_dispatcher(agent: str, prompt: str, **kwargs: Any) -> str:
        dispatched.append(agent)
        return "<verdict>decision: pass note: ok</verdict>"

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", passing_dispatcher
    )
    assert run_pipeline(tmp_path, branch="feat-test", base="main") == EXIT_OK
    assert AGENT_POOL[1] in dispatched
    assert AGENT_POOL[0] not in dispatched


@pytest.mark.req(["REQ-REVECON-002"])
def test_an_abandoned_generalist_record_still_names_the_generalist() -> None:
    """A generalist the round stopped waiting for is still on the record.

    The round's claim is that what ran is what the state names, and a
    reviewer cut off by the stage's budget was dispatched and never
    answered. Its record is the abandoned one; if that record stopped
    carrying ``agent``, the state would silently name nobody and the
    rotation would stick.

    Driven through the real attempt class rather than a timed round:
    a round that abandons a reviewer has to spend the stage's minimum
    dispatch budget first, and the invariant under test does not
    depend on the clock.
    """
    never = threading.Event()

    def never_answers(agent: str) -> dict[str, Any]:
        never.wait(10)
        return {"agent": agent, "decision": "pass", "note": ""}

    attempt = _ReviewAttempt("gamma")
    attempt.start(never_answers, threading.Event())

    record = attempt.record_or_abandon()

    assert record["agent"] == "gamma"
    assert record["decision"] == DECISION_TIMEOUT
    assert _generalist_of([{}, {}, record]) == "gamma"


def test_a_held_back_sibling_is_classified_d_only_once_the_marker_is_written(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The stage-2 write alone does not weaken the push hold-back; the marker does.

    Landing this phase made ``write_review_state`` live for the first
    time, and ``_write_sticky_failure_marker`` is a no-op unless the
    state file already exists — so the marker now fires for the first
    time on a stage-4.5 hold-back. Two consequences ride on it, and
    this pins the one the gate reads: a held-back sibling is classified
    (d) and stops holding back other pushes.

    The middle assertion is the correction the review made to the
    implementer's own account: the stage-2 write passes
    ``stage_failed=None`` and ``stages_completed=[]``, so it satisfies
    neither (c) nor (d) and the sibling falls through to the (a) checks
    exactly as it did with no file at all.
    """
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    worktree_list_output = f"worktree {sibling.resolve()}\nHEAD refs/heads/feat-wip\n"

    def fake_run(args: list[str], **kwargs: Any) -> _FakeProc:
        if "rev-parse" in args:
            return _FakeProc(returncode=0, stdout="feat-wip")
        if "merge-base" in args:
            return _FakeProc(returncode=1, stdout="")
        return _FakeProc(returncode=0, stdout="")

    monkeypatch.setattr("subprocess.run", fake_run)

    def check() -> str | None:
        return _check_sibling_worktree_state(
            tmp_path, sibling, "main", worktree_list_output
        )

    # No state at all: the sibling's unmerged branch holds the push back.
    assert check() is not None

    # Stage 2's write on its own changes nothing.
    record_review_round(
        sibling,
        generalist="qa-strategist",
        ephemeral_branch="feat-wip",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
    )
    assert check() is not None

    # The marker is what reaches (d).
    _write_sticky_failure_marker(sibling, "feat-wip", ["sibling"], ["abc1234"])
    assert check() is None


def _review_stage_with_git(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """A git repo with a ``feat-x`` branch and only dispatch/state stubbed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _make_branch(repo, "feat-x", "wip: one")
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: repo,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )
    return repo


def _install_counting_dispatcher(
    monkeypatch: pytest.MonkeyPatch, *, decision: str = "pass", note: str = "ok"
) -> list[str]:
    """Install a fake dispatcher returning one verdict and recording agents."""
    dispatched: list[str] = []

    def fake_dispatcher(agent: str, prompt: str, **kwargs: Any) -> str:
        dispatched.append(agent)
        return f"<verdict>decision: {decision} note: {note}</verdict>"

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", fake_dispatcher
    )
    return dispatched


def test_review_state_reuses_the_review_of_an_unchanged_tree(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two runs on the same tree and base pay for one review."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    dispatched = _install_counting_dispatcher(monkeypatch)

    rc, reason, note = _run_review_stage(repo, "feat-x", "main", "default")
    assert (rc, reason, note) == (None, None, None)
    assert len(dispatched) == 3

    state = read_review_state(repo)
    assert state is not None
    assert state["tree_hash"] == _git(repo, "rev-parse", "feat-x^{tree}")
    assert state["base_sha"] == _git(repo, "rev-parse", "main")
    assert state["verdict"] == "proceed"
    assert state["open_findings"] == []
    assert state["review_summary"]["dispatch_count"] == 3

    dispatched.clear()
    capsys.readouterr()
    rc, reason, note = _run_review_stage(repo, "feat-x", "main", "default")
    assert (rc, reason, note) == (None, None, None)
    assert dispatched == [], "an unchanged tree must not be re-reviewed"
    err = capsys.readouterr().err
    assert f"[merge_to_main] reusing the review of tree {state['tree_hash']}" in err
    reused = read_review_state(repo)
    assert reused is not None
    assert reused["review_summary"]["dispatch_count"] == 0


def test_the_review_stage_records_the_sweep_list_and_the_reused_round_keeps_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Stage 2 records the sweep list; the reused round carries it through."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    dispatched = _install_counting_dispatcher(monkeypatch)

    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None
    assert len(dispatched) == 3
    state = read_review_state(repo)
    assert state is not None
    sweep = state[REVIEW_STATE_SWEEP_LIST_KEY]
    assert sweep["anchor_commit"] == _git(repo, "rev-parse", "feat-x")
    assert "file-0.txt" in sweep["covered_files"]

    dispatched.clear()
    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None
    assert dispatched == []
    reused = read_review_state(repo)
    assert reused is not None
    assert reused[REVIEW_STATE_SWEEP_LIST_KEY] == sweep


def test_the_review_stage_re_anchors_the_sweep_list_when_the_branch_moves(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A moved branch commit makes the old sweep list stale."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    dispatched = _install_counting_dispatcher(monkeypatch)

    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None
    state = read_review_state(repo)
    assert state is not None
    old_anchor = state[REVIEW_STATE_SWEEP_LIST_KEY]["anchor_commit"]

    (repo / "file-1.txt").write_text("second\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "second change")
    new_head = _git(repo, "rev-parse", "feat-x")
    assert new_head != old_anchor

    dispatched.clear()
    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None
    assert len(dispatched) == 3
    updated = read_review_state(repo)
    assert updated is not None
    assert updated[REVIEW_STATE_SWEEP_LIST_KEY]["anchor_commit"] == new_head
    assert "file-1.txt" in updated[REVIEW_STATE_SWEEP_LIST_KEY]["covered_files"]


def test_the_review_stage_hands_a_recorded_sweep_list_to_the_prompt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Round 2 on the same branch is prompted with round 1's list."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    prompts: list[str] = []

    def capturing_dispatcher(agent: str, prompt: str, **kwargs: Any) -> str:
        prompts.append(prompt)
        return "<verdict>decision: pass note: ok</verdict>"

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", capturing_dispatcher
    )
    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None
    state = read_review_state(repo)
    assert state is not None
    anchor = state[REVIEW_STATE_SWEEP_LIST_KEY]["anchor_commit"]
    assert anchor == _git(repo, "rev-parse", "feat-x")

    state["verdict"] = "iterate"
    write_review_state(repo, state)
    prompts.clear()
    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None

    assert prompts
    assert all(anchor in prompt for prompt in prompts)
    assert all("re-derive the whole diff" in prompt for prompt in prompts)
    assert all("Diffstat:" not in prompt for prompt in prompts)


def test_review_state_is_invalidated_by_a_tracked_file_change(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A tracked file changed moves the tree hash, so the review runs again."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    dispatched = _install_counting_dispatcher(monkeypatch)

    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None
    state = read_review_state(repo)
    assert state is not None
    old_tree = state["tree_hash"]

    dispatched.clear()
    (repo / "file-0.txt").write_text("changed\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "change a tracked file")

    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")
    assert rc is None
    assert len(dispatched) == 3
    updated = read_review_state(repo)
    assert updated is not None
    assert updated["tree_hash"] != old_tree
    assert updated["tree_hash"] == _git(repo, "rev-parse", "feat-x^{tree}")


def test_review_state_is_invalidated_by_a_base_move(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A moved base is a different diff, so the review runs again."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    dispatched = _install_counting_dispatcher(monkeypatch)

    assert _run_review_stage(repo, "feat-x", "main", "default")[0] is None
    state = read_review_state(repo)
    assert state is not None
    old_base = state["base_sha"]

    dispatched.clear()
    _git(repo, "checkout", "main")
    (repo / "main-only.txt").write_text("moved\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base moves")

    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")
    assert rc is None
    assert len(dispatched) == 3
    updated = read_review_state(repo)
    assert updated is not None
    assert updated["base_sha"] != old_base
    assert updated["base_sha"] == _git(repo, "rev-parse", "main")


def test_review_state_is_invalidated_when_the_last_verdict_was_not_a_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A non-passing round left findings open, so the same tree is re-reviewed."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    dispatched = _install_counting_dispatcher(
        monkeypatch, decision="needs_adjustment", note="fix the finding"
    )

    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")
    assert rc == EXIT_REVIEW_FAILURE
    state = read_review_state(repo)
    assert state is not None
    assert state["verdict"] == "iterate"
    assert len(state["open_findings"]) == 3
    tree_hash = state["tree_hash"]

    dispatched = _install_counting_dispatcher(monkeypatch)
    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")
    assert rc is None
    assert len(dispatched) == 3, (
        "the same tree and base must re-review when the last verdict was not a pass"
    )
    updated = read_review_state(repo)
    assert updated is not None
    assert updated["verdict"] == "proceed"
    assert updated["tree_hash"] == tree_hash


def test_review_state_records_no_hashes_outside_a_git_repo(tmp_path: Path) -> None:
    """A missing hash is written, never raises, and never matches for reuse."""
    record_review_round(
        tmp_path,
        generalist="qa-strategist",
        ephemeral_branch="feat/x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="proceed",
    )
    state = read_review_state(tmp_path)
    assert state is not None
    assert state["tree_hash"] is None
    assert state["base_sha"] is None
    assert _review_state_is_reusable(state, tmp_path, "feat/x", "main") is False


def test_record_review_round_preserves_a_recorded_sweep_list(
    tmp_path: Path,
) -> None:
    """A round that does not pass a sweep list keeps the one on disk."""
    sweep = {
        "anchor_commit": "abc123",
        "base": "main",
        "branch": "feat/x",
        "covered_files": ["a.py"],
        "created_at": "2026-12-23T00:00:00Z",
    }
    record_review_round(
        tmp_path,
        generalist="qa-strategist",
        ephemeral_branch="feat/x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        sweep_list=sweep,
    )
    record_review_round(
        tmp_path,
        generalist="python-pro",
        ephemeral_branch="feat/x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[{"agent": "python-pro"}],
        verdict="proceed",
    )
    state = read_review_state(tmp_path)
    assert state is not None
    assert state[REVIEW_STATE_SWEEP_LIST_KEY] == sweep
    assert state["generalist"] == "python-pro"
    assert state["verdict"] == "proceed"
    assert state["reviewers_invoked"] == [{"agent": "python-pro"}]


def test_record_review_round_replaces_an_explicit_sweep_list(tmp_path: Path) -> None:
    """An explicitly passed sweep list is what the next reader sees."""
    first = {
        "anchor_commit": "abc123",
        "base": "main",
        "branch": "feat/x",
        "covered_files": ["a.py"],
    }
    second = {
        "anchor_commit": "def456",
        "base": "main",
        "branch": "feat/x",
        "covered_files": ["a.py", "b.py"],
    }
    record_review_round(
        tmp_path,
        ephemeral_branch="feat/x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        sweep_list=first,
    )
    record_review_round(
        tmp_path,
        ephemeral_branch="feat/x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        sweep_list=second,
    )
    state = read_review_state(tmp_path)
    assert state is not None
    assert state[REVIEW_STATE_SWEEP_LIST_KEY] == second


def test_updating_the_sweep_list_does_not_clobber_round_fields(
    tmp_path: Path,
) -> None:
    """The locked read-modify-write keeps the round's fields intact."""
    open_findings = [
        {
            "agent": "python-pro",
            "decision": "needs_adjustment",
            "note": "add a type hint",
        }
    ]
    reviewers_invoked = [{"agent": "python-pro", "decision": "needs_adjustment"}]
    record_review_round(
        tmp_path,
        generalist="qa-strategist",
        ephemeral_branch="feat/x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=reviewers_invoked,
        verdict="iterate",
        open_findings=open_findings,
    )
    sweep = {
        "anchor_commit": "abc123",
        "base": "main",
        "branch": "feat/x",
        "covered_files": ["a.py"],
    }

    record_review_sweep_list(tmp_path, sweep)

    state = read_review_state(tmp_path)
    assert state is not None
    assert state[REVIEW_STATE_SWEEP_LIST_KEY] == sweep
    assert state["generalist"] == "qa-strategist"
    assert state["verdict"] == "iterate"
    assert state["open_findings"] == open_findings
    assert state["reviewers_invoked"] == reviewers_invoked
    assert not (tmp_path / ".review-state.json.tmp").exists()


def test_focused_review_dispatches_only_the_reviewer_with_open_findings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A one-reviewer focused re-review dispatches one reviewer and proceeds."""
    record_review_round(
        tmp_path,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-test",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        open_findings=[
            {
                "agent": "python-pro",
                "decision": "needs_adjustment",
                "note": "add a type hint to the public function",
            }
        ],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: tmp_path,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )
    seen: list[tuple[str, str]] = []

    def fake_dispatcher(agent: str, prompt: str, **kwargs: Any) -> str:
        seen.append((agent, prompt))
        return "<verdict>decision: pass note: ok</verdict>"

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", fake_dispatcher
    )

    rc, reason, note = _run_review_stage(tmp_path, "feat-test", "main", "default")

    assert (rc, reason, note) == (None, None, None)
    assert [agent for agent, _prompt in seen] == ["python-pro"]
    prompt = seen[0][1]
    assert "add a type hint to the public function" in prompt
    assert "python-pro" in prompt
    state = read_review_state(tmp_path)
    assert state is not None
    assert state["verdict"] == "proceed"
    assert state["open_findings"] == []
    assert state["review_summary"]["dispatch_count"] == 1
    # The generalist did not run, so the rotation did not advance.
    assert read_review_generalist(tmp_path) == AGENT_POOL[0]


def test_a_focused_review_that_blocks_still_blocks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A focused round is the same gate: a block still blocks."""
    record_review_round(
        tmp_path,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-test",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        open_findings=[
            {
                "agent": "python-pro",
                "decision": "needs_adjustment",
                "note": "fix the unsafe path",
            }
        ],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: tmp_path,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )
    _install_counting_dispatcher(monkeypatch, decision="block", note="still unsafe")

    rc, reason, _note = _run_review_stage(tmp_path, "feat-test", "main", "default")

    assert rc == EXIT_REVIEW_FAILURE
    assert reason is not None
    assert "still unsafe" in reason
    state = read_review_state(tmp_path)
    assert state is not None
    assert state["verdict"] == "block"
    assert [f["agent"] for f in state["open_findings"]] == ["python-pro"]


def test_a_focused_review_that_passes_proceeds_through_the_pipeline(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """One reviewer's focused pass aggregates to proceed, not iterate."""
    record_review_round(
        tmp_path,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-test",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        open_findings=[
            {
                "agent": "python-pro",
                "decision": "needs_adjustment",
                "note": "fix it",
            }
        ],
    )
    dispatched = _install_counting_dispatcher(monkeypatch)
    _review_stage_stubs(monkeypatch, tmp_path)
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[], stub_run_review=False)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._write_merge_log",
        lambda *args, **kwargs: None,
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main", no_cleanup=True)

    assert rc == EXIT_OK
    assert dispatched == ["python-pro"]


@pytest.mark.req(["REQ-REVECON-002"])
def test_a_focused_review_of_a_generalist_finding_keeps_the_rotation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A generalist's own open finding focuses the round on the generalist."""
    record_review_round(
        tmp_path,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-test",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        open_findings=[
            {
                "agent": AGENT_POOL[0],
                "decision": "needs_adjustment",
                "note": "address the generalist finding",
            }
        ],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: tmp_path,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )
    dispatched = _install_counting_dispatcher(monkeypatch)

    rc, _, _ = _run_review_stage(tmp_path, "feat-test", "main", "default")

    assert rc is None
    assert dispatched == [AGENT_POOL[0]]
    assert read_review_generalist(tmp_path) == AGENT_POOL[0]


def test_focused_review_reports_a_new_defect_outside_the_findings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The focused prompt does not blind the reviewer to a new problem.

    Behavioural: the fixture branch carries a defect outside the open
    finding, and the reviewer reading the branch reports it. The round's
    verdict carries the new defect and the pipeline stops.
    """
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    (repo / "defect.py").write_text("def broken(:\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "introduce an unparsable function")
    record_review_round(
        repo,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        open_findings=[
            {
                "agent": "python-pro",
                "decision": "needs_adjustment",
                "note": "the old finding: add a type hint",
            }
        ],
    )
    prompts: list[str] = []

    def reviewer(agent: str, prompt: str, **kwargs: Any) -> str:
        prompts.append(prompt)
        source = (repo / "defect.py").read_text()
        if "def broken(:" in source:
            return (
                "<verdict>decision: needs_adjustment note: new defect outside "
                "the findings: defect.py's function has an empty parameter list"
                "</verdict>"
            )
        return "<verdict>decision: pass note: ok</verdict>"

    monkeypatch.setattr("mahavishnu.core.merge_to_main._default_dispatcher", reviewer)

    rc, reason, _note = _run_review_stage(repo, "feat-x", "main", "default")

    assert rc == EXIT_REVIEW_FAILURE
    assert reason is not None
    assert "defect.py" in reason
    assert prompts and "the old finding" in prompts[0]
    state = read_review_state(repo)
    assert state is not None
    assert state["verdict"] == "iterate"
    assert any("defect.py" in finding["note"] for finding in state["open_findings"])


def test_run_review_with_a_reviewer_subset_dispatches_only_that_subset() -> None:
    """A focused round dispatches the subset it was given, nothing else."""
    dispatched: list[str] = []

    def dispatcher(agent: str, prompt: str) -> str:
        dispatched.append(agent)
        return "<verdict>decision: pass note: ok</verdict>"

    results = run_review(
        "python-pro",
        AGENT_POOL,
        "review this diff",
        dispatcher,
        attempts=1,
        reviewers=["python-pro"],
    )

    assert [record["agent"] for record in results] == ["python-pro"]
    assert dispatched == ["python-pro"]


def test_focused_reviewers_requires_an_iterate_verdict() -> None:
    """Only an iterate round narrows the next review to its finders."""
    findings = [
        {
            "agent": "python-pro",
            "decision": "needs_adjustment",
            "note": "fix it",
        }
    ]

    assert _focused_reviewers(findings, recorded_verdict="iterate") == ["python-pro"]
    for verdict in (
        "error",
        "timeout",
        "unreadable",
        "unsafe",
        "block",
        "proceed",
        None,
    ):
        assert _focused_reviewers(findings, recorded_verdict=verdict) is None, (
            f"a recorded {verdict!r} round must not narrow the ensemble"
        )


@pytest.mark.parametrize(
    "recorded_verdict",
    ["error", "timeout", "unreadable", "unsafe", "block", "proceed"],
)
def test_a_recorded_non_iterate_round_re_runs_the_full_ensemble(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    recorded_verdict: str,
) -> None:
    """A non-iterate round never narrows the next review to one reviewer.

    A round that ended error/timeout/unreadable/unsafe can still record
    the one reviewer that answered as a finding; narrowing to it would
    let one pass outrank a reviewer that was never reached.
    """
    record_review_round(
        tmp_path,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-test",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict=recorded_verdict,
        open_findings=[
            {
                "agent": "python-pro",
                "decision": "needs_adjustment",
                "note": "fix the finding",
            }
        ],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: tmp_path,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )
    dispatched = _install_counting_dispatcher(monkeypatch)

    rc, _, _ = _run_review_stage(tmp_path, "feat-test", "main", "default")

    assert rc is None
    assert len(dispatched) == 3, (
        f"a recorded {recorded_verdict} round must not narrow the ensemble"
    )


def test_an_empty_reviewer_subset_normalises_to_the_full_ensemble() -> None:
    """None and [] both mean full ensemble, for dispatch and focused rule."""
    assert _normalise_focused_reviewers(None) is None
    assert _normalise_focused_reviewers([]) is None
    assert _normalise_focused_reviewers(["python-pro", "python-pro"]) == ["python-pro"]


def test_run_review_with_an_empty_reviewer_subset_dispatches_the_ensemble() -> None:
    """An empty subset must not dispatch the ensemble under a focused rule."""
    dispatched: list[str] = []

    def dispatcher(agent: str, prompt: str) -> str:
        dispatched.append(agent)
        return "<verdict>decision: pass note: ok</verdict>"

    results = run_review(
        "python-pro",
        AGENT_POOL,
        "review this diff",
        dispatcher,
        attempts=1,
        reviewers=[],
    )

    assert len(results) == 3
    assert len(dispatched) == 3


def test_a_focused_one_reviewer_proceed_is_reusable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A focused proceed after an iterate round is a review the skip may reuse."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    record_review_round(
        repo,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        open_findings=[
            {
                "agent": "python-pro",
                "decision": "needs_adjustment",
                "note": "fix it",
            }
        ],
    )
    dispatched = _install_counting_dispatcher(monkeypatch)

    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")

    assert rc is None
    assert dispatched == ["python-pro"]
    state = read_review_state(repo)
    assert state is not None
    assert state["verdict"] == "proceed"
    assert _review_state_is_reusable(state, repo, "feat-x", "main") is True

    dispatched.clear()
    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")
    assert rc is None
    assert dispatched == []


def test_a_focused_round_that_ended_error_is_not_reusable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An incomplete focused round is never reused and re-asks the ensemble."""
    repo = _review_stage_with_git(monkeypatch, tmp_path)
    record_review_round(
        repo,
        generalist=AGENT_POOL[0],
        ephemeral_branch="feat-x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
        verdict="iterate",
        open_findings=[
            {
                "agent": "python-pro",
                "decision": "needs_adjustment",
                "note": "fix it",
            }
        ],
    )
    dispatched: list[str] = []

    def failing_dispatcher(agent: str, prompt: str, **kwargs: Any) -> Any:
        dispatched.append(agent)
        return DispatchFailure(note=f"{DISPATCH_FAILED_PERMANENT_PREFIX}server refused")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._default_dispatcher", failing_dispatcher
    )

    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")

    assert rc is not None
    assert rc != EXIT_OK
    assert dispatched == ["python-pro"]
    state = read_review_state(repo)
    assert state is not None
    assert state["verdict"] == "error"
    assert _review_state_is_reusable(state, repo, "feat-x", "main") is False

    dispatched = _install_counting_dispatcher(monkeypatch)
    rc, _, _ = _run_review_stage(repo, "feat-x", "main", "default")
    assert rc is None
    assert len(dispatched) == 3


def test_aggregate_focused_one_reviewer_pass_proceeds() -> None:
    assert (
        aggregate_verdicts([{"decision": "pass", "note": ""}], focused=True)
        == "proceed"
    )


def test_aggregate_focused_any_block_blocks() -> None:
    verdicts = [
        {"decision": "pass", "note": ""},
        {"decision": "block", "note": "x"},
    ]
    assert aggregate_verdicts(verdicts, focused=True) == "block"


def test_aggregate_focused_needs_adjustment_iterates() -> None:
    verdicts = [
        {"decision": "pass", "note": ""},
        {"decision": "needs_adjustment", "note": "x"},
    ]
    assert aggregate_verdicts(verdicts, focused=True) == "iterate"


def test_aggregate_focused_dispatch_error_is_error() -> None:
    assert (
        aggregate_verdicts([{"decision": "error", "note": "x"}], focused=True)
        == "error"
    )


def test_aggregate_full_ensemble_keeps_its_two_of_three_quorum() -> None:
    verdicts = [
        {"decision": "pass", "note": ""},
        {"decision": "pass", "note": ""},
        {"decision": "needs_adjustment", "note": "minor"},
    ]
    assert aggregate_verdicts(verdicts, focused=False) == "proceed"


def test_aggregate_any_block_blocks() -> None:
    verdicts = [
        {"decision": "pass", "note": ""},
        {"decision": "block", "note": "x"},
        {"decision": "pass", "note": ""},
    ]
    assert aggregate_verdicts(verdicts) == "block"


def test_aggregate_two_pass_proceeds() -> None:
    verdicts = [
        {"decision": "pass", "note": ""},
        {"decision": "pass", "note": ""},
        {"decision": "needs_adjustment", "note": "minor"},
    ]
    assert aggregate_verdicts(verdicts) == "proceed"


def test_aggregate_one_pass_iterates() -> None:
    verdicts = [
        {"decision": "pass", "note": ""},
        {"decision": "needs_adjustment", "note": "x"},
        {"decision": "needs_adjustment", "note": "y"},
    ]
    assert aggregate_verdicts(verdicts) == "iterate"


def test_aggregate_all_needs_adjustment_iterates() -> None:
    verdicts = [
        {"decision": "needs_adjustment", "note": "a"},
        {"decision": "needs_adjustment", "note": "b"},
        {"decision": "needs_adjustment", "note": "c"},
    ]
    assert aggregate_verdicts(verdicts) == "iterate"


def test_crackerjack_invocation_pinned_to_run_v() -> None:
    """REQ-013 CI guard: invocation starts with `crackerjack run -v ` and lacks `-p`.

    The publish stage (`-p`) must never fire on the merge path; this
    assertion is the regex-equivalent of the spec invariant
    "any -p anywhere → fail".
    """
    assert CRACKERJACK_INVOCATION.startswith("crackerjack run -v ")
    assert "-p" not in CRACKERJACK_INVOCATION


def test_run_crackerjack_gate_invokes_run_v_with_fast_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """REQ-013: subprocess runs ``crackerjack run -v -f`` in worktree.

    The merge gate uses the ``-f`` (fast hooks only) flag so the gate
    finishes in seconds rather than the ~5 minutes the comprehensive
    suite takes; the comprehensive suite is still expected to pass
    via the SessionEnd hook's pre-merge check (or CI), not on the
    merge path itself. The publish stage (``-p``) is still
    forbidden — see ``test_crackerjack_invocation_omits_publish_flag``.

    Monkeypatches ``subprocess.run`` so the test does not actually
    invoke crackerjack (operator-driven; would require a full venv +
    fixtures the test env cannot reproduce cheaply).
    """
    captured: dict[str, object] = {}

    class _Result:
        returncode = 0
        stdout = ""
        stderr = ""

    def fake_run(cmd: list[str], **kwargs: object) -> _Result:
        captured["cmd"] = cmd
        captured["kwargs"] = kwargs
        return _Result()

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    rc, output = run_crackerjack_gate(tmp_path)

    assert rc == 0
    assert output == ""
    # Exact subprocess call per spec REQ-013: ``crackerjack run -v -f``.
    assert captured["cmd"] == ["crackerjack", "run", "-v", "-f"]
    assert captured["kwargs"]["cwd"] == tmp_path
    assert captured["kwargs"]["capture_output"] is True
    assert captured["kwargs"]["text"] is True


def test_run_crackerjack_gate_propagates_returncode_and_both_streams(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Non-zero exit and both streams propagate to the caller.

    crackerjack writes its failure detail to **stdout**, so a wrapper that
    returned only stderr left the call site holding an exit code and no
    diagnostic. The merge-gate decision is still made at the call site
    (which maps any non-zero exit to ``EXIT_CRACKERJACK_FAILURE = 2``).
    """

    class _Result:
        returncode = 7
        stdout = "ruff: 3 errors found\n"
        stderr = "hook failed\n"

    def fake_run(cmd: list[str], **kwargs: object) -> _Result:
        return _Result()

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    rc, output = run_crackerjack_gate(tmp_path)
    assert rc == 7
    assert output == "ruff: 3 errors found\nhook failed\n"


def test_gate_failure_prints_the_gate_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A gate failure has to say why.

    The stage bound the gate's second return value to ``_gate_stderr`` and
    dropped it, so ``EXIT_CRACKERJACK_FAILURE`` arrived with nothing to
    read and the only way to learn the cause was to reproduce the gate by
    hand.
    """
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.check_execution_index_current",
        lambda _root, _base: None,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda _root: (7, "ruff: 3 errors found\n"),
    )

    rc, reason = _run_crackerjack_stage(tmp_path, "main", False)

    assert rc == EXIT_CRACKERJACK_FAILURE
    assert reason is not None
    assert "crackerjack quality gate failed" in reason
    assert "ruff: 3 errors found" in reason
    err = capsys.readouterr().err
    assert "crackerjack gate failed (exit 7)" in err
    assert "ruff: 3 errors found" in err


# ── run_pipeline: stage-2 verdict mapping (REQ-004) ─────────────────────


def _stub_helpers_for_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    *,
    verdicts: list[dict[str, str]],
    stub_run_review: bool = True,
) -> None:
    """Stub the helpers ``run_pipeline`` composes so the test exercises
    only the stage-2 verdict → exit-code mapping.

    The stubs for stages 3-6 are always-success (``(0, "")``) so the
    only variable in the test is the canned ``verdicts`` list. The
    ``run_review`` stub returns the canned list verbatim; the real
    ``aggregate_verdicts`` is invoked to apply the spec §4.4 rule order.

    ``stub_run_review=False`` leaves the real ``run_review`` in place,
    for a test that exercises the generalist rotation itself.
    """
    if stub_run_review:
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.run_review",
            lambda *args, **kwargs: verdicts,
        )
    # The review names the repository the branch belongs to, so the pool
    # forks the reviewer's worktree from the right place.
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: Path("/tmp/review-repo"),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *args, **kwargs: (0, ""),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_formatter_drift_preflight",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_squash_merge",
        lambda *args, **kwargs: (0, ""),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_push",
        lambda *args, **kwargs: (0, ""),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_cleanup",
        lambda *args, **kwargs: (0, ""),
    )
    # Stage 4.5 — pre-push consolidation gate (per new decision doc).
    # Default: gate passes (clears), no held-back siblings, no
    # ineligible commits. Tests that exercise the gate override these.
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_consolidation_gate",
        lambda *args, **kwargs: (True, [], []),
    )
    # The MCP tool-surface check reads git, so it needs a real
    # repository; these tests exercise the stage-2 verdict mapping and
    # stub every other stage. Its own behaviour is covered by
    # tests/unit/core/test_merge_to_main_surface_guard.py.
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._check_mcp_tool_surface",
        lambda *args, **kwargs: [],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._write_held_back_log",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._write_sticky_failure_marker",
        lambda *args, **kwargs: None,
    )


def test_run_pipeline_proceeds_when_review_three_pass(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Three ``pass`` verdicts → aggregate returns ``"proceed"`` → EXIT_OK.

    The pipeline continues to stages 3-6 (all stubbed to success) and
    returns ``EXIT_OK = 0``. Asserts the spec §4.4 rule
    "≥2 pass → proceed" via the exit code.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {"agent": "performance-review-specialist", "decision": "pass", "note": "ok"},
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_OK


def test_run_pipeline_proceeds_when_two_pass_and_one_is_unreachable(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Two ``pass`` verdicts and an unreachable reviewer → EXIT_OK.

    The third reviewer was never reached — the pool refused the
    dispatch, which the parser records as ``error``. Two reviewers
    read the change and both approved it, so the quorum is met and
    the merge proceeds. The unreachable reviewer is not a veto; it is
    the absence of a third voice.

    The console says so: a merge that lands on a two-reviewer review
    must not read, afterwards, as a full three-reviewer approval.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {
            "agent": "performance-review-specialist",
            "decision": "error",
            "note": "the dispatch failed",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_OK
    stderr = capsys.readouterr().err
    assert "one reviewer was not reached" in stderr


def test_run_pipeline_stops_when_a_reviewers_answer_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An unreadable reply stops the merge, even with two passes.

    A reviewer that answered and whose answer the pipeline cannot read
    is not a missing voice: it might have been an objection. So this
    one vetoes the quorum, where a dispatch failure -- nobody asked --
    does not.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {
            "agent": "performance-review-specialist",
            "decision": "unreadable",
            "note": "malformed: the reply carried more than one verdict block",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    assert outcome["exit_code"] == EXIT_REVIEW_UNAVAILABLE
    reason = outcome["reason"]
    assert reason is not None
    assert "could not be read" in reason
    # The reason carries the per-reviewer verdicts, so the operator can
    # see which reviewer could not be read and why.
    assert "performance-review-specialist: unreadable" in reason


def test_run_pipeline_stops_when_a_reviewer_ran_unsandboxed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An isolation breach stops the merge, even with two passes.

    A reviewer that ran in the shared checkout had its verdict thrown
    away, and the review must not be carried by the other two
    reviewers' passes. The reason says which failure it was, because
    the remedy differs: this one needs the pool's isolation fixed, not
    the review re-run.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {
            "agent": "performance-review-specialist",
            "decision": "unsafe",
            "note": (
                "the dispatch failed permanently: worktree isolation was "
                "requested but the dispatch ran without an isolated checkout"
            ),
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    assert outcome["exit_code"] == EXIT_REVIEW_UNAVAILABLE
    reason = outcome["reason"]
    assert reason is not None
    assert "without the isolated checkout" in reason
    assert "performance-review-specialist: unsafe" in reason


def test_a_merge_on_a_partial_review_says_so_in_the_record(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A merge that landed on two reviewers must not read as three.

    The quorum was reached, so the merge proceeds -- but one reviewer
    was never reached, and the operator's record has to say so. The
    note travels on the outcome and into the durable dev-log entry.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {
            "agent": "performance-review-specialist",
            "decision": "error",
            "note": "the dispatch failed: the pool reported status 'rate_limited'",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    logged: list[dict[str, object]] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._write_merge_log",
        lambda *args, **kwargs: logged.append(kwargs),
    )

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    assert outcome["exit_code"] == EXIT_OK
    note = outcome["review_note"]
    assert note is not None
    assert "reached its quorum" in note
    # The note names which reviewer was not reached, and why.
    assert "performance-review-specialist: error" in note
    assert "rate_limited" in note
    # And the DURABLE record carries it too.
    assert logged, "the merge must reach the audit log"
    assert "reached its quorum" in str(logged[0]["review_note"])


def test_run_pipeline_reports_cleanup_failure_after_a_successful_merge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A non-zero cleanup rc is EXIT_CLEANUP_FAILURE — and it lands late.

    ``prune-merged --path`` exits non-zero when the named worktree is
    owned by no configured repository, when the owning repository's
    scan fails, and when the scan succeeds but yields no candidate for
    a worktree that still exists. All three happen AFTER the squash
    merge and the push have already succeeded, so exit 5 means "the
    merge stands, the cleanup did not happen" — the operator has to
    verify. It does NOT mean the merge failed.

    The REASON reaches stderr: the CLI's diagnostic is the only place
    it exists, and the pipeline used to discard it, which left exit 5
    as a code to look up rather than a diagnosis.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {"agent": "performance-review-specialist", "decision": "pass", "note": "ok"},
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_cleanup",
        lambda *args, **kwargs: (
            1,
            "No configured repository owns the worktree at /tmp/wt",
        ),
    )
    logged: list[dict[str, object]] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._write_merge_log",
        lambda *args, **kwargs: logged.append(kwargs),
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_CLEANUP_FAILURE
    assert logged, "the cleanup failure must reach the audit log"
    assert logged[0]["cleanup_performed"] is False
    assert logged[0]["outcome"] == "cleanup_failed"
    assert "No configured repository owns the worktree" in capsys.readouterr().err
    # The DURABLE trail carries the reason too. It used to record only
    # that the cleanup failed, which left the reason in transient
    # stderr -- the operator's record said "something went wrong" and
    # nothing else.
    assert "No configured repository owns the worktree" in str(
        logged[0]["cleanup_error"]
    )


def test_run_pipeline_iterates_when_no_progress(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """One ``pass`` + two ``needs_adjustment`` → iterate → EXIT_REVIEW_FAILURE.

    The pipeline aborts at stage 2 with no progress made. Stages 3-6
    are not invoked (the verdict gate short-circuits).
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {
            "agent": "critical-audit-specialist",
            "decision": "needs_adjustment",
            "note": "lint",
        },
        {
            "agent": "performance-review-specialist",
            "decision": "needs_adjustment",
            "note": "x",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)

    # Track whether stage 3 was reached.
    crackerjack_called: list[bool] = []
    real_crackerjack_called = lambda *a, **kw: (
        crackerjack_called.append(True) or 0,
        "",
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        real_crackerjack_called,
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_REVIEW_FAILURE
    assert crackerjack_called == [], "stage 3 must not run after iterate verdict"


def test_the_pipeline_carries_the_reviewers_that_did_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The reason carries the verdicts, because nothing else does.

    The MCP surface gets the exit code and the outcome and never sees
    the console. The per-reviewer verdicts are printed to stderr, so a
    reason that points at "the review note above" points at content the
    caller does not have -- and the one thing an operator needs when
    the ensemble did not complete is what the reviewers who did answer
    said.

    The fixture is a NO-QUORUM one on purpose: two passes and an
    unreachable third reviewer reach the quorum and proceed, so a test
    built from that fixture would pin the proceed path rather than the
    incomplete one.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {
            "agent": "critical-audit-specialist",
            "decision": "error",
            "note": "the dispatch failed",
        },
        {
            "agent": "performance-review-specialist",
            "decision": "error",
            "note": "the dispatch failed",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    assert outcome["exit_code"] == EXIT_REVIEW_UNAVAILABLE
    reason = outcome["reason"]
    assert reason is not None
    assert "python-pro: pass" in reason
    assert "critical-audit-specialist: error" in reason
    assert "performance-review-specialist: error" in reason
    # The errored reviewer's note is the cause, and it travels too.
    assert "the dispatch failed" in reason
    # And the reason does not claim which reviewers answered: an `error`
    # is the pipeline's own word, and the reviewer it belongs to never
    # answered at all.
    assert "did answer" not in reason


def test_a_rejected_merge_also_carries_the_verdicts(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A rejected merge's operator gets the finding, not just the fact.

    The exit code says the review did not approve; the reason says
    what each reviewer said -- which is where the finding is, and the
    case where it matters most. Only the incomplete-review path
    carried the verdicts, which left the rejected path with nothing
    but a sentence.
    """
    verdicts = [
        {
            "agent": "python-pro",
            "decision": "needs_adjustment",
            "note": "add a type hint to the public function",
        },
        {
            "agent": "critical-audit-specialist",
            "decision": "block",
            "note": "the auth path is unsafe",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    assert outcome["exit_code"] == EXIT_REVIEW_FAILURE
    reason = outcome["reason"]
    assert reason is not None
    assert "add a type hint to the public function" in reason
    assert "the auth path is unsafe" in reason


def test_a_long_note_cannot_flood_the_outcome(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The outcome is bounded, whatever a reviewer's notes say.

    The reason travels with the exit code to every surface that reads
    the outcome, so no note may make it unbounded. The bound is the
    per-note cap the stderr path applies, once per reviewer.

    The fixture is the REJECTED path on purpose. A single verdict
    with decision 'error' aggregates to the incomplete review, so a
    test built from one would exercise the exit-6 path -- and a
    regression that unbound only the rejected path would pass it.
    """
    verdicts = [
        {
            "agent": f"reviewer-{index}",
            "decision": "block",
            "note": "x" * 5000,
        }
        for index in range(3)
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    # The MCP surface carries what the console carries, so the note cap
    # is the stderr path's own. A shorter cap here truncates the very
    # finding the reason exists to deliver, to an operator who cannot
    # read stderr.
    assert REASON_NOTE_LIMIT == MAX_NOTE_LENGTH

    assert outcome["exit_code"] == EXIT_REVIEW_FAILURE
    reason = outcome["reason"]
    assert reason is not None
    # And the note is DELIVERED whole. The bound above would not notice
    # a regression that shortened the note on the way out, and the
    # identity above would not notice one that raised it; these two
    # together do.
    assert "x" * REASON_NOTE_LIMIT in reason
    assert "x" * (REASON_NOTE_LIMIT + 1) not in reason
    # Three reviewers, three notes at the cap, and the prose around
    # them -- the whole of it.
    assert len(reason) < 3 * (REASON_NOTE_LIMIT + 128)


def test_the_reason_does_not_carry_a_credential(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The reason carries notes, so it must not carry a secret.

    The note travels with the exit code to every surface that reads
    the outcome, including ones this code does not control. A reviewer
    that copies a secret out of the diff under review would otherwise
    land it in a result somebody pastes into an issue.
    """
    secret = "the build failed with ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": secret},
        {
            "agent": "critical-audit-specialist",
            "decision": "error",
            "note": "the dispatch failed: rate_limited",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    reason = outcome["reason"]
    assert reason is not None
    assert "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789" not in reason
    assert "<redacted>" in reason


def test_the_reason_does_not_claim_answers_that_never_came(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """When no reviewer answered, the reason does not say that three did.

    The verdicts are listed either way -- an operator needs to see
    that each of the three failed and why -- but the wording must not
    turn the pipeline's own `error` marker into a reviewer's answer.
    """
    verdicts = [
        {
            "agent": "python-pro",
            "decision": "error",
            "note": "the dispatch failed: rate_limited",
        },
        {
            "agent": "critical-audit-specialist",
            "decision": "error",
            "note": "the dispatch failed: rate_limited",
        },
        {
            "agent": "performance-review-specialist",
            "decision": "error",
            "note": "the dispatch failed: rate_limited",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    assert outcome["exit_code"] == EXIT_REVIEW_UNAVAILABLE
    reason = outcome["reason"]
    assert reason is not None
    assert reason.count(": error") == 3
    assert "rate_limited" in reason
    assert "did answer" not in reason


def test_run_pipeline_blocks_on_any_block_verdict(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Any single ``block`` → aggregate returns ``"block"`` → EXIT_REVIEW_FAILURE.

    Per spec §4.4 rule order: any block is highest-priority; the pipeline
    aborts at stage 2 regardless of the other two verdicts. Stages 3-6
    are not invoked.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "block", "note": "security"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {"agent": "performance-review-specialist", "decision": "pass", "note": "ok"},
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)

    crackerjack_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *a, **kw: (crackerjack_called.append(True) or 0, ""),
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_REVIEW_FAILURE
    assert crackerjack_called == [], "stage 3 must not run after block verdict"


def test_run_pipeline_reports_an_unavailable_review_with_its_own_code(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A review that could not be completed has its own exit code.

    One reviewer passed and two were never reached, so the ensemble did
    not complete: there is no quorum, and the pipeline stops -- the
    merge does not proceed. It says which kind of failure it was: the
    code was never rejected, and a re-run is the remedy. A rejection
    and an unreachable reviewer must not look the same to whoever reads
    the exit code.

    The fixture is a NO-QUORUM one on purpose. Two passes and an
    unreachable third reviewer reach the quorum and proceed; the
    exit-6 path is the one where the ensemble could not complete.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {
            "agent": "critical-audit-specialist",
            "decision": "error",
            "note": "the dispatch failed: rate_limited",
        },
        {
            "agent": "performance-review-specialist",
            "decision": "error",
            "note": "the dispatch failed: rate_limited",
        },
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)

    crackerjack_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *a, **kw: (crackerjack_called.append(True) or 0, ""),
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_REVIEW_UNAVAILABLE
    assert crackerjack_called == [], "stage 3 must not run after an unavailable review"


def test_run_pipeline_review_none_skips_stage_two(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``--review none`` skips stage 2 entirely (user responsibility).

    The pipeline runs stages 3-6 directly. With all-stub-success
    helpers, returns ``EXIT_OK = 0``. Asserts that ``run_review`` is
    never invoked.
    """
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[])

    review_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_review",
        lambda *a, **kw: review_called.append(True) or [],
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main", review_mode="none")
    assert rc == EXIT_OK
    assert review_called == [], "stage 2 must not run when review_mode='none'"


def test_run_pipeline_stops_before_review_when_formatters_would_rewrite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Formatter drift is caught before the review is spent."""
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[])
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_formatter_drift_preflight",
        lambda *args, **kwargs: "drift on a.py",
    )
    review_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_review_stage",
        lambda *args, **kwargs: review_called.append(True) or (None, None, None),
    )

    outcome = run_pipeline_detailed(tmp_path, branch="feat-test", base="main")

    assert outcome["exit_code"] == EXIT_FORMATTER_DRIFT
    assert outcome["reason"] == "drift on a.py"
    assert review_called == []


def test_the_formatter_preflight_reports_drift_and_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = DriftScanResult(
        findings=(
            DriftFinding(path="a.py", hook="ruff-format", change_kind="formatting"),
            DriftFinding(path="b.json", hook="format-json", change_kind="formatting"),
        ),
        problems=(),
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.scan_gate_formatter_drift",
        lambda _root: result,
    )

    reason = _run_formatter_drift_preflight(tmp_path)

    assert reason is not None
    assert "2 tracked file(s)" in reason
    assert "a.py" in reason
    assert "b.json" in reason
    assert "format-json, ruff-format" in reason
    err = capsys.readouterr().err
    assert "a.py: ruff-format would rewrite it (formatting)" in err
    assert not (tmp_path / "a.py").exists()


def test_the_formatter_preflight_allows_a_clean_scan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.scan_gate_formatter_drift",
        lambda _root: DriftScanResult(findings=(), problems=()),
    )
    assert _run_formatter_drift_preflight(tmp_path) is None


def test_the_formatter_preflight_reports_problems_without_blocking(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.scan_gate_formatter_drift",
        lambda _root: DriftScanResult(findings=(), problems=("no git",)),
    )
    assert _run_formatter_drift_preflight(tmp_path) is None
    assert "formatter pre-flight problem: no git" in capsys.readouterr().err


def test_the_formatter_preflight_does_not_mask_a_scan_exception(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def explode(_root: Path) -> DriftScanResult:
        raise RuntimeError("boom")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.scan_gate_formatter_drift", explode
    )
    assert _run_formatter_drift_preflight(tmp_path) is None
    assert "could not run: boom" in capsys.readouterr().err


def test_the_formatter_preflight_propagates_an_unexpected_scan_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """An unexpected scan error is a bug in the probe, not a merge veto.

    Only the exception surface the scanner documents (``OSError`` for
    mirror I/O, ``RuntimeError`` for an unavailable scan) is absorbed;
    anything else propagates so the bug is not hidden.
    """

    def explode(_root: Path) -> DriftScanResult:
        raise ValueError("bug in the scan")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.scan_gate_formatter_drift", explode
    )
    with pytest.raises(ValueError, match="bug in the scan"):
        _run_formatter_drift_preflight(tmp_path)


def test_run_pipeline_crackerjack_failure_blocks_merge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Non-zero crackerjack gate → ``EXIT_CRACKERJACK_FAILURE = 2``.

    Stages 2 (review) and 3 (gate) are stubbed to return success / fail
    respectively. Stages 4-6 must not run after a non-zero gate.
    """
    _stub_helpers_for_pipeline(
        monkeypatch,
        verdicts=[
            {"agent": "python-pro", "decision": "pass", "note": "ok"},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
            {
                "agent": "performance-review-specialist",
                "decision": "pass",
                "note": "ok",
            },
        ],
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_crackerjack_gate",
        lambda *a, **kw: (7, "ruff: 3 errors\n"),
    )

    squash_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_squash_merge",
        lambda *a, **kw: (squash_called.append(True) or 0, ""),
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_CRACKERJACK_FAILURE
    assert squash_called == [], "stage 4 must not run after crackerjack failure"


def test_run_pipeline_isolates_the_reviewers_on_the_branch_under_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The reviewer's checkout holds the code being reviewed.

    The isolated worktree is created *from* a ref. Pointing it at the
    merge base would put the reviewer on the trunk's code and not on
    the code it was asked to judge — the reviewer would have to read
    the diff by absolute path to see the change at all. The base
    branch belongs to stage 4's rebase, not to the reviewer's
    checkout.
    """
    seen: dict[str, Any] = {}

    def fake_run_review(*args: Any, **kwargs: Any) -> list[dict[str, str]]:
        dispatcher = kwargs["dispatcher"]
        dispatcher("python-pro", "review this")
        return [
            {"agent": "python-pro", "decision": "pass", "note": "ok"},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
            {
                "agent": "performance-review-specialist",
                "decision": "pass",
                "note": "ok",
            },
        ]

    def fake_dispatch(
        agent: str,
        prompt: str,
        *,
        worktree: dict[str, Any] | None = None,
        timeout: float | None = None,
        cancel: object = None,
        steer_dir: Path | None = None,
    ) -> str:
        seen["worktree"] = worktree
        seen["timeout"] = timeout
        return "<verdict>decision: pass note: ok</verdict>"

    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.dispatch_review", fake_dispatch
    )
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[])
    monkeypatch.setattr("mahavishnu.core.merge_to_main.run_review", fake_run_review)

    rc = run_pipeline(tmp_path, branch="feat-under-review", base="main")

    assert rc == EXIT_OK
    option = seen["worktree"]
    assert option is not None
    assert option["isolation"] == "worktree"
    assert option["on_completion"] == "discard"
    assert option["base_branch"] == "feat-under-review"
    assert option["base_branch"] != "main"


def test_run_pipeline_names_the_repository_in_the_review_prompt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The prompt names the repository the branch belongs to.

    The pool forks the reviewer's isolated worktree from the
    repository named in the prompt. Without that name the pool falls
    back to its own working directory, and a merge reviewing a branch
    in another repository asked for a worktree of a branch that does
    not exist there — every cross-repo merge died at stage 2.

    The repository is the **main checkout**, not the reviewer's
    worktree: a worktree under ``~/.local/state`` is outside the
    operator's allowed repository roots.
    """
    repo_root = tmp_path / "the-repo"
    seen: dict[str, Any] = {}

    def fake_run_review(*args: Any, **kwargs: Any) -> list[dict[str, str]]:
        seen["prompt"] = kwargs["prompt"]
        return [
            {"agent": "python-pro", "decision": "pass", "note": "ok"},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
            {
                "agent": "performance-review-specialist",
                "decision": "pass",
                "note": "ok",
            },
        ]

    _stub_helpers_for_pipeline(monkeypatch, verdicts=[])
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: repo_root,
    )
    monkeypatch.setattr("mahavishnu.core.merge_to_main.run_review", fake_run_review)

    rc = run_pipeline(tmp_path, branch="feat-cross-repo", base="main")

    assert rc == EXIT_OK
    assert f"Repository: {repo_root}/.git" in seen["prompt"]


# ── run_pipeline: stage 4.5 pre-push consolidation gate ────────────────
# Per `docs/decisions/2026-10-13-prepushconsolidationgate.md`.


def test_run_pipeline_proceeds_when_consolidation_gate_passes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Gate clears → stage 5 push runs → EXIT_OK.

    Stub: gate returns ``(True, [], [])`` — no held-back siblings, no
    ineligible commits. Pipeline continues to push + cleanup; final
    return is ``EXIT_OK``.
    """
    _stub_helpers_for_pipeline(
        monkeypatch,
        verdicts=[
            {"agent": "python-pro", "decision": "pass", "note": ""},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": ""},
            {"agent": "performance-review-specialist", "decision": "pass", "note": ""},
        ],
    )
    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_OK


def test_run_pipeline_holds_back_when_consolidation_gate_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Gate holds back → push NOT invoked → stage 6 cleanup NOT invoked
    → pipeline returns EXIT_OK (held back is not a failure).

    The held-back path writes the dev-log entry via
    ``_write_held_back_log`` and the sticky-failure marker via
    ``_write_sticky_failure_marker``; both are verified by recorder.
    """
    _stub_helpers_for_pipeline(
        monkeypatch,
        verdicts=[
            {"agent": "python-pro", "decision": "pass", "note": ""},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": ""},
            {"agent": "performance-review-specialist", "decision": "pass", "note": ""},
        ],
    )
    held_back_siblings = [
        "sibling .worktrees/repo/b: branch 'feat-wip' has unmerged commits"
    ]
    ineligible_commits = ["deadbeef0000"]
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_consolidation_gate",
        lambda *a, **kw: (False, held_back_siblings, ineligible_commits),
    )
    log_writes: list[dict[str, object]] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._write_held_back_log",
        lambda *a, **kw: log_writes.append({"args": a, "kwargs": kw}),
    )
    sticky_writes: list[dict[str, object]] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._write_sticky_failure_marker",
        lambda *a, **kw: sticky_writes.append({"args": a, "kwargs": kw}),
    )

    push_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_push",
        lambda *a, **kw: (push_called.append(True) or 0, ""),
    )
    cleanup_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_cleanup",
        lambda *a, **kw: (cleanup_called.append(True) or 0, ""),
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")
    assert rc == EXIT_OK, "held back returns EXIT_OK (squash-merge succeeded locally)"
    assert push_called == [], "stage 5 push must not run after gate hold-back"
    assert cleanup_called == [], "stage 6 cleanup must not run after gate hold-back"
    assert len(log_writes) == 1, "dev-log entry must be written on hold-back"
    assert len(sticky_writes) == 1, "sticky-failure marker must be written on hold-back"


def test_run_pipeline_consolidation_gate_bypassed_via_no_consolidation_gate_flag(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``no_consolidation_gate=True`` → gate NOT invoked → push runs.

    Per the decision doc: ``--no-consolidation-gate`` on the CLI
    (``python -m mahavishnu.core.merge_to_main --no-consolidation-gate``)
    is the operator escape hatch (e.g., emergency hotfix). The gate
    function must not be called when this flag is set. The flag is
    deliberately not on the ``mahavishnu_merge_to_main`` MCP tool.
    """
    _stub_helpers_for_pipeline(
        monkeypatch,
        verdicts=[
            {"agent": "python-pro", "decision": "pass", "note": ""},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": ""},
            {"agent": "performance-review-specialist", "decision": "pass", "note": ""},
        ],
    )
    gate_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_consolidation_gate",
        lambda *a, **kw: (gate_called.append(True) or True, [], []),
    )

    rc = run_pipeline(
        tmp_path,
        branch="feat-test",
        base="main",
        no_consolidation_gate=True,
    )
    assert rc == EXIT_OK
    assert gate_called == [], "gate must not run when no_consolidation_gate=True"


def test_run_pipeline_consolidation_gate_runs_regardless_of_no_push(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``no_push=True`` → gate STILL runs (the gate is independent of
    the push step).

    Per the decision doc: the gate is a pre-push check that evaluates
    co-located worktrees and pending commits. Whether the user opts
    to push does not change whether the gate should evaluate. If the
    gate holds back with ``no_push=True``, the pipeline still returns
    EXIT_OK (the held-back state is recorded but push was not going
    to fire anyway).
    """
    _stub_helpers_for_pipeline(
        monkeypatch,
        verdicts=[
            {"agent": "python-pro", "decision": "pass", "note": ""},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": ""},
            {"agent": "performance-review-specialist", "decision": "pass", "note": ""},
        ],
    )
    gate_called: list[bool] = []
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._run_consolidation_gate",
        lambda *a, **kw: (gate_called.append(True) or True, [], []),
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main", no_push=True)
    assert rc == EXIT_OK
    assert gate_called == [True], (
        "gate is a pre-push check independent of push; it evaluates "
        "regardless of --no-push"
    )


def test_consolidation_gate_sibling_worktree_check_passes_on_merged_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """State (a1): sibling branch HEAD ancestor of local main → passes.

    Verifies ``_check_sibling_worktree_state`` returns ``None`` when
    the sibling is listed in ``git worktree list --porcelain`` and
    its branch HEAD is an ancestor of local main (regular merge or
    fast-forward case).
    """
    sibling = tmp_path / "sibling-a"
    sibling.mkdir()
    worktree_list_output = (
        f"worktree {sibling.resolve()}\nHEAD refs/heads/feat-merged\n"
    )

    def fake_run(args, **kwargs):
        if "merge-base" in args:
            return _FakeProc(returncode=0, stdout="")  # ancestor → rc 0
        if "rev-parse" in args:
            return _FakeProc(returncode=0, stdout="feat-merged")
        if "log" in args:
            return _FakeProc(returncode=0, stdout="")  # no squash-merge commit
        return _FakeProc(returncode=0, stdout="")

    monkeypatch.setattr("subprocess.run", fake_run)
    result = _check_sibling_worktree_state(
        tmp_path, sibling, "main", _parse_worktree_paths(worktree_list_output)
    )
    assert result is None, "merged sibling (state a1) must pass the gate"


def test_consolidation_gate_sibling_worktree_check_passes_on_squash_merge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """State (a2): squash-merge commit on local main with subject
    ``merge: <branch> -> main`` → passes.

    The branch HEAD is NOT an ancestor of local main (squash-merge
    creates a new commit), but the squash-merge commit's subject
    matches the canonical template, so the branch is "merged" via
    the squash-merge convention.
    """
    sibling = tmp_path / "sibling-sq"
    sibling.mkdir()
    worktree_list_output = (
        f"worktree {sibling.resolve()}\nHEAD refs/heads/feat-squash\n"
    )

    def fake_run(args, **kwargs):
        if "merge-base" in args:
            return _FakeProc(returncode=1, stdout="")  # NOT an ancestor
        if "rev-parse" in args:
            return _FakeProc(returncode=0, stdout="feat-squash")
        if "log" in args:
            # Local main has the squash-merge commit with matching subject
            return _FakeProc(
                returncode=0,
                stdout="abc1234 merge: feat-squash -> main\ndef5678 other commit",
            )
        return _FakeProc(returncode=0, stdout="")

    monkeypatch.setattr("subprocess.run", fake_run)
    result = _check_sibling_worktree_state(
        tmp_path, sibling, "main", _parse_worktree_paths(worktree_list_output)
    )
    assert result is None, (
        "squash-merged sibling (state a2 via commit subject match) must pass the gate"
    )


def test_consolidation_gate_sibling_worktree_check_holds_back_on_unrelated_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Negative case: branch not ancestor AND no matching squash-merge
    commit → holds back.

    Regression test for the squash-merge detection: even though the
    new (a2) check recognizes squash-merge commits, it must NOT
    treat an unrelated branch as merged just because a different
    squash-merge commit is on local main.
    """
    sibling = tmp_path / "sibling-x"
    sibling.mkdir()
    worktree_list_output = (
        f"worktree {sibling.resolve()}\nHEAD refs/heads/feat-unrelated\n"
    )

    def fake_run(args, **kwargs):
        if "merge-base" in args:
            return _FakeProc(returncode=1, stdout="")  # NOT an ancestor
        if "rev-parse" in args:
            return _FakeProc(returncode=0, stdout="feat-unrelated")
        if "log" in args:
            # Local main has a squash-merge for a DIFFERENT branch
            return _FakeProc(
                returncode=0,
                stdout="abc1234 merge: feat-other -> main",
            )
        return _FakeProc(returncode=0, stdout="")

    monkeypatch.setattr("subprocess.run", fake_run)
    result = _check_sibling_worktree_state(
        tmp_path, sibling, "main", _parse_worktree_paths(worktree_list_output)
    )
    assert result is not None
    assert "feat-unrelated" in result


def test_consolidation_gate_sibling_worktree_check_fails_on_wip_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """State (no-match): sibling branch HEAD NOT ancestor of main →
    holds back.

    Verifies ``_check_sibling_worktree_state`` returns a reason
    string when the sibling has unmerged WIP.
    """
    sibling = tmp_path / "sibling-wip"
    sibling.mkdir()
    worktree_list_output = f"worktree {sibling.resolve()}\nHEAD refs/heads/feat-wip\n"

    def fake_run(args, **kwargs):
        if "rev-parse" in args:
            return _FakeProc(returncode=0, stdout="feat-wip")
        if "merge-base" in args:
            return _FakeProc(returncode=1, stdout="")
        return _FakeProc(returncode=0, stdout="")

    monkeypatch.setattr("subprocess.run", fake_run)
    result = _check_sibling_worktree_state(
        tmp_path, sibling, "main", _parse_worktree_paths(worktree_list_output)
    )
    assert result is not None
    assert "feat-wip" in result


def test_consolidation_gate_sibling_worktree_check_passes_on_sticky_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """State (d): sibling has ``.review-state.json`` with
    ``stage_failed`` non-null → passes (explicitly abandoned).
    """
    sibling = tmp_path / "sibling-d"
    sibling.mkdir()
    state_path = sibling / ".review-state.json"
    state_path.write_text(
        '{"schema_version": 1, "stage_failed": "user_abandoned"}',
    )
    worktree_list_output = f"worktree {sibling.resolve()}\nHEAD refs/heads/feat-x\n"

    # rev-parse / merge-base would fail (WIP), but state (d) short-circuits
    # before they run. So no subprocess mocking needed.
    result = _check_sibling_worktree_state(
        tmp_path, sibling, "main", _parse_worktree_paths(worktree_list_output)
    )
    assert result is None


def test_consolidation_gate_sibling_worktree_check_passes_on_no_worktree_entry(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """State (b): sibling appears in ``<worktree-base>/<basename>/`` but
    NOT in ``git worktree list --porcelain`` → passes (pruned).
    """
    sibling = tmp_path / "sibling-b"
    sibling.mkdir()
    # Worktree list is empty (sibling was pruned from git but the
    # directory still exists on disk — the gate tolerates this).
    worktree_list_output = ""
    result = _check_sibling_worktree_state(
        tmp_path, sibling, "main", _parse_worktree_paths(worktree_list_output)
    )
    assert result is None


def _add_worktree(repo: Path, path: Path, branch: str) -> None:
    """Register ``path`` as a worktree of ``repo`` on a new ``branch`` off main."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _git(repo, "worktree", "add", "-b", branch, str(path), "main")


def test_parse_worktree_paths_is_membership_not_prefix(tmp_path: Path) -> None:
    """Only ``worktree <path>`` lines count, and a parent path is not a member.

    The defect this guards: ``.../docs`` is a substring of
    ``.../docs/fleet-standardisation-blocker1`` in the raw porcelain
    text, so the old substring test reported the container as live.
    """
    nested = tmp_path / "docs" / "inner"
    porcelain = f"worktree {nested}\nHEAD 0123abcd\nbranch refs/heads/docs/inner\n\n"

    paths = _parse_worktree_paths(porcelain)

    assert paths == frozenset({str(nested.resolve())})
    assert str((tmp_path / "docs").resolve()) not in paths


def test_consolidation_gate_container_directory_does_not_hold_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A container directory holding a live worktree must not hold the push back.

    ``docs/`` is not a git repository; it only holds the real worktree
    ``docs/inner``. Its path is a prefix of a porcelain ``worktree``
    line, which the old substring test mistook for liveness, so
    ``rev-parse`` failed in it and every push was held back with
    "cannot determine branch HEAD".
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    repo_dir = tmp_path / "base" / "repo"
    self_wt = repo_dir / "self"
    container = repo_dir / "docs"
    _add_worktree(repo, self_wt, "self")
    _add_worktree(repo, container / "inner", "docs/inner")
    monkeypatch.chdir(repo)
    porcelain = _git(repo, "worktree", "list", "--porcelain")
    # The regression's precondition: the container is a substring.
    assert str(container.resolve()) in porcelain

    reason = _check_sibling_worktree_state(
        self_wt, container, "main", _parse_worktree_paths(porcelain)
    )
    assert reason is None

    # And end to end: the gate run from `self` sees `docs` as a sibling
    # and clears.
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.get_worktree_base_path",
        lambda: tmp_path / "base",
    )
    assert container in _list_repo_worktrees(self_wt)
    gate_clear, held_back, ineligible = _run_consolidation_gate(self_wt, "main")
    assert held_back == []
    assert ineligible == []
    assert gate_clear is True


def test_consolidation_gate_live_sibling_with_unmerged_commits_holds_back(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A genuinely live sibling with unmerged commits still holds the push back.

    The membership fix must not turn the check into a no-op: real WIP
    is exactly what the gate exists to protect.
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    repo_dir = tmp_path / "base" / "repo"
    self_wt = repo_dir / "self"
    wip = repo_dir / "wip"
    _add_worktree(repo, self_wt, "self")
    _add_worktree(repo, wip, "feat/wip")
    (wip / "wip.txt").write_text("wip\n")
    _git(wip, "add", ".")
    _git(wip, "commit", "-m", "wip: unmerged")
    monkeypatch.chdir(repo)
    paths = _parse_worktree_paths(_git(repo, "worktree", "list", "--porcelain"))

    reason = _check_sibling_worktree_state(self_wt, wip, "main", paths)

    assert reason == "sibling wip: branch 'feat/wip' has unmerged commits"


def test_consolidation_gate_pruned_sibling_passes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A pruned worktree whose directory was recreated passes (state b)."""
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    repo_dir = tmp_path / "base" / "repo"
    self_wt = repo_dir / "self"
    gone = repo_dir / "gone"
    _add_worktree(repo, self_wt, "self")
    _add_worktree(repo, gone, "feat/gone")
    shutil.rmtree(gone)
    _git(repo, "worktree", "prune")
    gone.mkdir()
    monkeypatch.chdir(repo)
    paths = _parse_worktree_paths(_git(repo, "worktree", "list", "--porcelain"))

    assert _check_sibling_worktree_state(self_wt, gone, "main", paths) is None


def test_consolidation_gate_names_a_broken_registered_worktree(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A registered worktree that is not a git repository is named as such.

    It still holds the push back -- its branch may carry WIP -- but the
    report says "not a git repository", not the generic HEAD failure.
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    repo_dir = tmp_path / "base" / "repo"
    self_wt = repo_dir / "self"
    broken = repo_dir / "broken"
    _add_worktree(repo, self_wt, "self")
    _add_worktree(repo, broken, "feat/broken")
    (broken / ".git").unlink()
    monkeypatch.chdir(repo)
    paths = _parse_worktree_paths(_git(repo, "worktree", "list", "--porcelain"))

    reason = _check_sibling_worktree_state(self_wt, broken, "main", paths)

    assert reason == "sibling broken: not a git repository"


def test_consolidation_gate_raw_porcelain_keeps_membership_semantics(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Raw porcelain text is parsed, never substring-tested.

    A caller passing the unparsed ``git worktree list --porcelain`` text
    (the parameter's former type) must get the same verdicts as the
    parsed set: a container directory holding live worktrees passes,
    and a registered worktree whose ``.git`` link is gone still holds
    the push back.
    """
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    repo_dir = tmp_path / "base" / "repo"
    self_wt = repo_dir / "self"
    container = repo_dir / "docs"
    broken = repo_dir / "broken"
    _add_worktree(repo, self_wt, "self")
    _add_worktree(repo, container / "inner", "docs/inner")
    _add_worktree(repo, container / "other", "docs/other")
    _add_worktree(repo, broken, "feat/broken")
    (broken / ".git").unlink()
    monkeypatch.chdir(repo)
    porcelain = _git(repo, "worktree", "list", "--porcelain")
    # The regression's precondition: the container is a substring.
    assert str(container.resolve()) in porcelain

    assert _check_sibling_worktree_state(self_wt, container, "main", porcelain) is None
    assert (
        _check_sibling_worktree_state(self_wt, broken, "main", porcelain)
        == "sibling broken: not a git repository"
    )


def test_consolidation_gate_lineage_check_passes_on_squash_merge_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pending commit with subject ``merge: <branch> -> <base>``
    (squash-merge template from ``run_squash_merge``) → eligible.

    Verifies the (α) eligibility-check accepts the squash-merge
    shape produced by stage 4.
    """
    captured: list[list[str]] = []

    def fake_run(argv: list[str], **_kwargs: object) -> _FakeProc:
        captured.append(argv)
        return _FakeProc(
            returncode=0,
            stdout="abc123|merge: feat-x -> main\ndef456|merge: feat-y -> main",
        )

    monkeypatch.setattr("subprocess.run", fake_run)
    ineligible = _check_pending_commit_eligibility("main")
    assert ineligible == []
    # The range is the commits stage 5 will push. Pinning it here
    # means a regression to `<base>..HEAD` fails here, not only in
    # the real-git tests further down.
    assert captured[0][-1] == "origin/main..main"


def test_consolidation_gate_lineage_check_fails_on_unauthorized_commit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pending commit with subject NOT matching squash template →
    ineligible (held back unless ``--no-consolidation-gate``).

    For v1: any commit whose subject does not start with
    ``merge: `` is ineligible.
    """
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **kw: _FakeProc(
            returncode=0,
            stdout="abc123|merge: feat-x -> main\ndef456|wip: typo\n",
        ),
    )
    ineligible = _check_pending_commit_eligibility("main")
    assert ineligible == ["def456"]


# ── eligibility range: real git repos, no mocks ──────────────────────
# The mocked tests above pin the *shape* check. They cannot catch a
# wrong revision range, because the range is part of the mocked argv.
# These tests build real repositories so the range is the real one.


def _git(repo: Path, *args: str) -> str:
    """Run a git command in ``repo`` and return its stdout."""
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def _init_repo(repo: Path) -> None:
    """Create a repo with one commit on ``main`` and a fake ``origin/main``."""
    _git(repo, "init", "--initial-branch=main")
    _git(repo, "config", "user.email", "les@wedgwoodwebworks.com")
    _git(repo, "config", "user.name", "les")
    (repo / "README.md").write_text("root\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "chore: root")
    # A remote-tracking ref that stands in for `origin/main` at the root
    # commit. The gate's documented range is `origin/main..main`.
    root = _git(repo, "rev-parse", "main")
    _git(repo, "update-ref", "refs/remotes/origin/main", root)


def _make_branch(repo: Path, name: str, *subjects: str) -> None:
    """Create ``name`` off ``main`` with one commit per subject."""
    _git(repo, "checkout", "-b", name)
    for index, subject in enumerate(subjects):
        (repo / f"file-{index}.txt").write_text(f"{subject}\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-m", subject)


def _squash_merge(repo: Path, branch: str, base: str = "main") -> None:
    """Reproduce stage 4: squash-merge ``branch`` onto ``base``."""
    _git(repo, "checkout", base)
    _git(repo, "merge", "--squash", branch)
    _git(repo, "commit", "-m", f"merge: {branch} -> {base}")


def test_consolidation_gate_ignores_the_merged_branchs_own_commits(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The branch's own commits must not count as ineligible pending commits.

    This is the production symptom: at stage 4.5 the worktree's HEAD is
    still the ephemeral branch (stage 4 lands the squash-merge in the
    main checkout), so a ``<base>..HEAD`` range enumerates exactly the
    commits the squash-merge just consumed. Every branch with an
    ordinary commit history then produced ineligible commits, and the
    gate held back every push.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _make_branch(repo, "feat-x", "wip: one", "wip: two")
    _squash_merge(repo, "feat-x")
    # HEAD is the ephemeral branch again, exactly as stage 4 leaves it.
    _git(repo, "checkout", "feat-x")
    monkeypatch.chdir(repo)

    gate_clear, held_back, ineligible = _run_consolidation_gate(repo, "main")

    assert ineligible == []
    assert held_back == []
    assert gate_clear is True


def test_consolidation_gate_flags_a_non_squash_commit_on_main(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A commit on ``main`` that is not squash-merge-shaped is still ineligible.

    The range fix must not turn the check into a no-op: a direct commit
    on the trunk is exactly what eligibility check (α) exists to catch.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    (repo / "direct.txt").write_text("direct\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "wip: direct commit on main")
    monkeypatch.chdir(repo)

    gate_clear, _held_back, ineligible = _run_consolidation_gate(repo, "main")

    assert ineligible == [_git(repo, "rev-parse", "main")]
    assert gate_clear is False


def test_consolidation_gate_accepts_a_squash_merge_commit_on_main(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A squash-merge-shaped commit on ``main`` is eligible (check α)."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    _make_branch(repo, "feat-y", "wip: one")
    _squash_merge(repo, "feat-y")
    monkeypatch.chdir(repo)

    gate_clear, _held_back, ineligible = _run_consolidation_gate(repo, "main")

    assert ineligible == []
    assert gate_clear is True


# ── landing ref: the squash must land on a real branch ────────────────


def test_resolve_base_asks_the_candidate_repository(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The base is resolved in the repository the work lives in.

    The merge MCP tool passes a worktree_root that is not the server's
    cwd, so a base resolved from the cwd names a branch of the wrong
    repository -- and the applicability probe, which reads that
    branch's ref, would be asking about a ref that does not exist
    there, failing closed on a merge that was fine.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _init_repo(elsewhere)
    _git(elsewhere, "remote", "add", "origin", "https://example.invalid/x.git")
    monkeypatch.chdir(elsewhere)

    # The candidate's repository has no origin remote, so its base is
    # the local branch -- even though the cwd's repository has one.
    assert _resolve_base(None, repo) == "main"
    assert _resolve_base(None, elsewhere) == "origin/main"


def test_resolve_local_branch_maps_origin_ref_to_local_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``origin/main`` resolves to ``main`` when the local branch exists.

    ``git checkout origin/main`` leaves a DETACHED HEAD, so the
    squash-merge would commit onto a floating ref that ``git gc``
    reclaims — ``main`` never moves, and stage 5 pushes a ``main`` that
    does not contain the work.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    # The resolution follows the repository it is handed, not the
    # process's current directory: the merge MCP tool passes a
    # worktree_root that is not the server's cwd.
    monkeypatch.chdir(tmp_path)

    assert _resolve_local_branch("origin/main", repo) == "main"


def test_resolve_local_branch_keeps_ref_without_local_counterpart(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A remote-tracking ref with no local branch is returned unchanged."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    # The resolution follows the repository it is handed, not the
    # process's current directory: the merge MCP tool passes a
    # worktree_root that is not the server's cwd.
    monkeypatch.chdir(tmp_path)

    assert _resolve_local_branch("origin/release-9", repo) == "origin/release-9"


def test_resolve_local_branch_keeps_local_branch_unchanged(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A base that is already a local branch is returned unchanged."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    # The resolution follows the repository it is handed, not the
    # process's current directory: the merge MCP tool passes a
    # worktree_root that is not the server's cwd.
    monkeypatch.chdir(tmp_path)

    assert _resolve_local_branch("main", repo) == "main"


def test_list_repo_worktrees_finds_siblings_excluding_self(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """``_list_repo_worktrees`` returns siblings from the parent
    directory (the repo dir under the worktree base), excluding the
    cwd worktree itself.

    Setup: ``<base>/<repo>/a`` + ``<base>/<repo>/b`` + ``<base>/<repo>/c``;
    cwd is ``<base>/<repo>/b``. Expected: ``[a, c]``.
    """
    base = tmp_path / "worktrees"
    repo_dir = base / "test-repo"
    repo_dir.mkdir(parents=True)
    (repo_dir / "a").mkdir()
    (repo_dir / "b").mkdir()
    (repo_dir / "c").mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.get_worktree_base_path",
        lambda: base,
    )
    cwd = repo_dir / "b"
    siblings = _list_repo_worktrees(cwd)
    sibling_names = [s.name for s in siblings]
    assert sibling_names == ["a", "c"]
    assert cwd not in siblings


def test_list_repo_worktrees_returns_empty_for_worktree_outside_base(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Worktrees NOT under the configured base return no siblings
    (no false positives for fresh checkouts or non-Vishnu worktrees).
    """
    base = tmp_path / "worktrees"
    base.mkdir()
    # Worktree path is at tmp_path/foo, NOT under base/
    cwd = tmp_path / "foo"
    cwd.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.get_worktree_base_path",
        lambda: base,
    )
    siblings = _list_repo_worktrees(cwd)
    assert siblings == []


# ── run_squash_merge: lands on local main, not detached HEAD ─────────────
# The historical implementation did ``git checkout <base>`` (default
# ``origin/main``) inside the worktree. That detached HEAD, so the
# squash-merge commit landed on a floating detached ref that got
# garbage-collected on cleanup. The fix relocates the squash-merge
# to the main checkout, where ``main`` is checked out as a real branch.


def test_run_squash_merge_refuses_a_checkout_that_detached_head(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A base that is not a branch must not put the squash on a floating ref.

    ``git checkout`` on a full ref that is not a local branch -- a tag,
    or another remote's tracking ref -- leaves HEAD detached. The
    squash would then land on a floating ref that ``git gc`` reclaims:
    ``main`` would never move, stage 5 would push a ``main`` without
    the work, and the pipeline would report success with the work lost.

    So the landing **verifies** its own result rather than trusting
    the spelling, puts the shared checkout back on the branch it was
    on, and refuses the merge.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )

    calls: list[list[str]] = []
    symbolic_ref_calls = 0

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        nonlocal symbolic_ref_calls
        calls.append(cmd)
        if cmd[:2] == ["git", "symbolic-ref"]:
            # The first query is before the checkout, the second after.
            # The checkout detaches HEAD, so the second answers
            # "detached": exit 1, no output.
            symbolic_ref_calls += 1
            if symbolic_ref_calls == 1:
                return _FakeProc(returncode=0, stdout="main\n", stderr="")
            return _FakeProc(returncode=1, stdout="", stderr="")
        return _FakeProc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    rc, stderr = run_squash_merge(worktree, "refs/tags/v1", "feature-x")

    assert rc == EXIT_REBASE_CONFLICT, f"expected the merge to be refused, got {rc}"
    assert "does not leave the checkout on a branch" in stderr

    # The advice must not send the operator back to a spelling that
    # detaches: `git checkout origin/main` detaches HEAD whenever the
    # repository has no local `main` for git to resolve it to.
    assert "Pass a branch that exists locally" in stderr
    assert "'origin/main' detaches HEAD too" in stderr

    # Nothing was committed: a squash on a floating ref is the failure.
    assert not any(c[:2] == ["git", "commit"] for c in calls)

    # The shared checkout was put back on the branch it was on, so the
    # next session does not find a detached HEAD in it.
    assert ["git", "checkout", "main"] in calls


def test_run_squash_merge_refuses_a_checkout_on_another_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Attached is not the same as attached to the base.

    The landing proves that its checkout left HEAD on *a* branch, which
    rules out the floating-ref squash. It does not, on its own, say
    which branch: a checkout that landed on some other branch would
    put the squash on the wrong branch -- the pipeline reporting
    success, and the work landing where nobody asked for it.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )

    calls: list[list[str]] = []
    symbolic_ref_calls = 0

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        nonlocal symbolic_ref_calls
        calls.append(cmd)
        if cmd[:2] == ["git", "symbolic-ref"]:
            # The first query is before the checkout, the second after.
            # The checkout left HEAD on a branch -- but not the base.
            symbolic_ref_calls += 1
            if symbolic_ref_calls == 1:
                return _FakeProc(returncode=0, stdout="main\n", stderr="")
            return _FakeProc(returncode=0, stdout="other\n", stderr="")
        return _FakeProc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    rc, stderr = run_squash_merge(worktree, "main", "feature-x")

    assert rc == EXIT_REBASE_CONFLICT, f"expected the merge to be refused, got {rc}"
    assert "left the checkout on 'other' instead of the base" in stderr

    # Nothing was committed: a squash on the wrong branch is the failure.
    assert not any(c[:2] == ["git", "commit"] for c in calls)

    # The shared checkout was put back on the branch it was on.
    assert ["git", "checkout", "main"] in calls


def test_run_squash_merge_reports_a_failed_restore_of_the_shared_checkout(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A restore that fails must be reported, not swallowed.

    The restore exists to put the shared checkout back on its branch
    after a detached checkout. If it fails, the checkout is left
    detached -- the exact state the check exists to prevent -- and the
    next session inherits it. Silence would make that invisible.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )

    calls: list[list[str]] = []
    symbolic_ref_calls = 0

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        nonlocal symbolic_ref_calls
        calls.append(cmd)
        if cmd[:2] == ["git", "symbolic-ref"]:
            symbolic_ref_calls += 1
            if symbolic_ref_calls == 1:
                return _FakeProc(returncode=0, stdout="main\n", stderr="")
            return _FakeProc(returncode=1, stdout="", stderr="")
        if cmd[:2] == ["git", "checkout"] and cmd[2] == "main":
            # Restoring the original branch fails.
            return _FakeProc(returncode=1, stdout="", stderr="could not switch back\n")
        return _FakeProc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    rc, _stderr = run_squash_merge(worktree, "refs/tags/v1", "feature-x")

    assert rc == EXIT_REBASE_CONFLICT
    assert "left on a detached HEAD" in capsys.readouterr().err


def test_run_squash_merge_does_not_claim_a_detachment_it_could_not_establish(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """ "Cannot tell" must not be reported as "detached".

    The attachment probe answers three different things: the branch,
    "detached", and "could not tell" -- a wedged git, a timeout, a root
    that is not a repository. The last one is not a fact about the
    checkout, so the refusal must not assert it. And when the checkout's
    state cannot be established, the branch it was on is unknown, so
    it cannot be put back -- which has to be said rather than left
    implicit.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        if cmd[:2] == ["git", "symbolic-ref"]:
            # Not a repository: exit 128, with an error.
            return _FakeProc(
                returncode=128,
                stdout="",
                stderr="fatal: not a git repository\n",
            )
        return _FakeProc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    rc, stderr = run_squash_merge(worktree, "refs/tags/v1", "feature-x")

    assert rc == EXIT_REBASE_CONFLICT
    assert "could not be established" in stderr
    assert "detached HEAD" not in stderr, (
        "the refusal asserted a detachment it could not establish"
    )
    assert "could not be established before the merge" in capsys.readouterr().err, (
        "the shared checkout was not put back, and nothing said so"
    )


def test_run_squash_merge_restores_a_dirty_shared_checkout_when_it_refuses(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A refusal must give the shared checkout's dirty tree back.

    The refusal path stashes the shared checkout's dirty tree like any
    other stage-4 outcome, so it has to restore it. The detached test
    above uses a clean tree, so it never exercises the restore.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )

    calls: list[list[str]] = []
    stash_sha = "a" * 40
    pushed_message: str | None = None
    symbolic_ref_calls = 0

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        nonlocal pushed_message, symbolic_ref_calls
        calls.append(cmd)
        if cmd[:2] == ["git", "symbolic-ref"]:
            # Attached before the checkout, detached after it.
            symbolic_ref_calls += 1
            if symbolic_ref_calls == 1:
                return _FakeProc(returncode=0, stdout="main\n", stderr="")
            return _FakeProc(returncode=1, stdout="", stderr="")
        if cmd[:3] == ["git", "status", "--porcelain"]:
            # Dirty tree.
            return _FakeProc(returncode=0, stdout="M  dirty.txt\n", stderr="")
        if cmd[:3] == ["git", "stash", "push"]:
            pushed_message = cmd[cmd.index("-m") + 1]
            return _FakeProc(returncode=0, stdout="", stderr="")
        if cmd[:3] == ["git", "stash", "list"]:
            assert pushed_message is not None, (
                "stash list was queried before the stash was pushed"
            )
            return _FakeProc(
                returncode=0,
                stdout=f"stash@{{0}} {stash_sha} On main: {pushed_message}\n",
                stderr="",
            )
        return _FakeProc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    rc, _stderr = run_squash_merge(worktree, "refs/tags/v1", "feature-x")

    assert rc == EXIT_REBASE_CONFLICT
    assert any(c[:3] == ["git", "stash", "push"] for c in calls), (
        "the dirty tree was never captured"
    )
    assert any(c[:3] == ["git", "stash", "apply"] for c in calls), (
        "the dirty tree was never restored"
    )


def test_run_squash_merge_lands_commit_on_main_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Stages 3-5 (checkout, merge --squash, commit) run in main checkout.

    Without this, ``run_squash_merge`` does everything in
    ``worktree_root``. The base that reaches this stage is the local
    branch the squash lands on: the pipeline resolves ``origin/main``
    to ``main`` before it gets here, because ``git checkout
    origin/main`` is a detached HEAD — the squash commit would land
    there and be GC'd on cleanup, and the pipeline would return exit 0
    with main never updated.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    # Pre-rebase SHA re-verification is skipped by leaving the state
    # file empty (read_review_state returns None → no SHA check).
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )

    # Capture every subprocess.run invocation so we can assert cwd.
    calls: list[tuple[list[str], dict[str, object]]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        calls.append((cmd, kwargs))
        # ``git symbolic-ref --quiet --short HEAD`` — HEAD is attached
        # to a branch, so the landing is on a branch and not a floating
        # ref.
        if cmd[:2] == ["git", "symbolic-ref"]:
            return _FakeProc(returncode=0, stdout="main\n", stderr="")
        return _FakeProc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    # Tell the production code where the real main checkout is.
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    rc, _stderr = run_squash_merge(worktree, "main", "feature-x")

    assert rc == 0

    # Index the calls by argv for easy lookup.
    by_argv: dict[tuple[str, ...], dict[str, object]] = {}
    for cmd, kwargs in calls:
        by_argv[tuple(cmd)] = kwargs

    # The rebase (step 1) still happens in the worktree.
    rebase = by_argv.get(("git", "rebase", "main"))
    assert rebase is not None, "rebase step missing"
    assert rebase["cwd"] == worktree

    # The checkout (step 3) now happens in the main checkout.
    checkout = by_argv.get(("git", "checkout", "main"))
    assert checkout is not None, "checkout step missing"
    assert checkout["cwd"] == main_checkout, (
        f"checkout must run in main checkout, got cwd={checkout['cwd']!r}"
    )

    # The squash-merge (step 4) and commit (step 5) also run there.
    squash = by_argv.get(("git", "merge", "--squash", "feature-x"))
    assert squash is not None, "merge --squash step missing"
    assert squash["cwd"] == main_checkout, (
        f"merge --squash must run in main checkout, got cwd={squash['cwd']!r}"
    )

    # Commit argv is ``["git", "commit", "-m", "merge: feature-x -> main"]``
    commit_calls = [
        (cmd, kw)
        for cmd, kw in calls
        if len(cmd) >= 2 and cmd[0] == "git" and cmd[1] == "commit"
    ]
    assert len(commit_calls) == 1, (
        f"expected exactly one commit call, got {len(commit_calls)}: "
        f"{[c[0] for c in commit_calls]}"
    )
    assert commit_calls[0][1]["cwd"] == main_checkout, (
        f"commit must run in main checkout, got cwd={commit_calls[0][1]['cwd']!r}"
    )


def test_run_squash_merge_captures_dirty_tree_in_main_checkout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Step 2.6 captures main_checkout dirty tree; step 6 restores it.

    Regression test for the
    ``feedback-squash-merge-pollutes-parent-index`` failure mode
    (observed 2026-10-16 in mcp-common). Without the stash, the
    main_checkout's pre-staged files (from prior sessions) are
    swept into the squash-merge commit. With the stash: ``git
    status --porcelain`` triggers ``git stash push
    --include-untracked``, then the entry is restored after the
    commit succeeds.

    The restore is by **identity**, not by position: the entry is
    applied by its SHA and dropped by a re-verified ``stash@{n}``.
    A bare ``git stash pop`` would pop whatever is on top of the
    shared stack, which is another session's entry whenever anyone
    else stashes in between.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    # ``git status --porcelain`` returns a dirty state (M / A / ??).
    # All other calls succeed.
    calls: list[tuple[list[str], dict[str, object]]] = []
    pushed_message: str | None = None
    stash_sha = "a" * 40

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        nonlocal pushed_message
        # First call: ``git status --porcelain`` — return dirty state.
        if cmd[:3] == ["git", "status", "--porcelain"]:
            proc = _FakeProc(
                returncode=0,
                stdout="M  mahavishnu/core/config.py\n?? untracked_file.txt\n",
            )
        # ``git stash push --include-untracked -m …`` — succeed, and
        # remember the message so the stack can be described back.
        elif cmd[:3] == ["git", "stash", "push"]:
            pushed_message = cmd[cmd.index("-m") + 1]
            proc = _FakeProc(returncode=0, stdout="", stderr="")
        # ``git stash list`` — report the entry this pipeline pushed.
        elif cmd[:3] == ["git", "stash", "list"]:
            assert pushed_message is not None, (
                "stash list was queried before the stash was pushed"
            )
            proc = _FakeProc(
                returncode=0,
                stdout=f"stash@{{0}} {stash_sha} On main: {pushed_message}\n",
                stderr="",
            )
        # ``git symbolic-ref --quiet --short HEAD`` — HEAD is attached
        # to a branch.
        elif cmd[:2] == ["git", "symbolic-ref"]:
            proc = _FakeProc(returncode=0, stdout="main\n", stderr="")
        else:
            proc = _FakeProc(returncode=0, stdout="", stderr="")
        calls.append((cmd, kwargs))
        return proc

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    rc, _stderr = run_squash_merge(worktree, "main", "feature-x")
    assert rc == 0

    # Find the stash-push, stash-apply, and commit calls (by argv
    # signature, normalizing the stash-push message which varies per run).
    stash_push_kwargs: dict[str, object] | None = None
    stash_apply_kwargs: dict[str, object] | None = None
    commit_kwargs: dict[str, object] | None = None
    for cmd, kw in calls:
        if cmd[:3] == ["git", "stash", "push"]:
            stash_push_kwargs = kw
        elif cmd[:3] == ["git", "stash", "apply"]:
            stash_apply_kwargs = kw
        elif cmd[:2] == ["git", "commit"]:
            commit_kwargs = kw

    # The stash push must include --include-untracked (catches both
    # staged AND untracked pollution, not just tracked-modified).
    assert stash_push_kwargs is not None, (
        f"expected `git stash push` in call sequence; "
        f"got argv first-3: {[c[:3] for c, _ in calls]}"
    )
    assert stash_push_kwargs["cwd"] == main_checkout, (
        f"stash push cwd must be main_checkout, got {stash_push_kwargs['cwd']!r}"
    )
    assert "--include-untracked" in (
        # cmd is the full argv; check it
        next(c for c, _ in calls if c[:3] == ["git", "stash", "push"])
    ), "stash push must include --include-untracked flag"

    # The restore must happen (the commit succeeded), and it must
    # restore by SHA — never by a bare positional pop.
    assert stash_apply_kwargs is not None, (
        "expected `git stash apply` after successful commit; not found"
    )
    assert stash_apply_kwargs["cwd"] == main_checkout, (
        f"stash apply cwd must be main_checkout, got {stash_apply_kwargs['cwd']!r}"
    )
    apply_argv = next(c for c, _ in calls if c[:3] == ["git", "stash", "apply"])
    # The entry is addressed by its SHA and never by a positional
    # ``stash@{n}``: the stack is shared with every other session, so a
    # position would name whatever happens to be on top.
    assert stash_sha in apply_argv, (
        f"stash apply must address the entry by SHA; got {apply_argv!r}"
    )
    assert not any(arg.startswith("stash@{") for arg in apply_argv), (
        f"stash apply must not address the entry by position; got {apply_argv!r}"
    )
    assert not any(
        c[:2] == ["git", "stash"] and len(c) == 3 and c[2] == "pop" for c, _ in calls
    ), "a bare `git stash pop` must not run against the shared stack"

    # The commit must still happen exactly once, in main_checkout.
    assert commit_kwargs is not None, "expected `git commit` in call sequence"
    assert commit_kwargs["cwd"] == main_checkout, (
        f"commit cwd must be main_checkout, got {commit_kwargs['cwd']!r}"
    )

    # Verify ordering: status → stash push → checkout → squash → commit
    # → stash apply. The push must come BEFORE the squash-merge; the
    # restore must come AFTER the commit.
    argvs = [c for c, _ in calls]
    push_idx = next(i for i, c in enumerate(argvs) if c[:3] == ["git", "stash", "push"])
    squash_idx = next(i for i, c in enumerate(argvs) if c[:2] == ["git", "merge"])
    commit_idx = next(i for i, c in enumerate(argvs) if c[:2] == ["git", "commit"])
    apply_idx = next(
        i for i, c in enumerate(argvs) if c[:3] == ["git", "stash", "apply"]
    )
    assert push_idx < squash_idx, (
        f"stash push must precede squash-merge; "
        f"push_idx={push_idx}, squash_idx={squash_idx}"
    )
    assert squash_idx < commit_idx, (
        f"squash-merge must precede commit; "
        f"squash_idx={squash_idx}, commit_idx={commit_idx}"
    )
    assert commit_idx < apply_idx, (
        f"commit must precede the stash restore; "
        f"commit_idx={commit_idx}, apply_idx={apply_idx}"
    )


def test_run_squash_merge_skips_stash_when_main_clean(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Clean main_checkout → no stash push, no stash pop.

    The new step 2.6 must be a no-op when ``git status --porcelain``
    returns empty. Otherwise a clean parent pays the cost of a
    unnecessary stash round-trip on every merge.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    call_sequence: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        call_sequence.append(cmd)
        if cmd[:3] == ["git", "status", "--porcelain"]:
            # Empty stdout = clean tree
            return _FakeProc(returncode=0, stdout="", stderr="")
        if cmd[:2] == ["git", "symbolic-ref"]:
            # HEAD is attached to a branch.
            return _FakeProc(returncode=0, stdout="main\n", stderr="")
        return _FakeProc(returncode=0, stdout="", stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    rc, _stderr = run_squash_merge(worktree, "main", "feature-x")
    assert rc == 0

    # No stash push, no stash pop should have fired.
    stash_pushes = [c for c in call_sequence if c[:3] == ["git", "stash", "push"]]
    stash_pops = [
        c
        for c in call_sequence
        if c[:2] == ["git", "stash"] and len(c) == 3 and c[2] == "pop"
    ]
    assert stash_pushes == [], (
        f"expected no stash push on clean tree; got {stash_pushes}"
    )
    assert stash_pops == [], f"expected no stash pop on clean tree; got {stash_pops}"


def test_run_squash_merge_preserves_stash_on_commit_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Commit fails → stash is preserved, not popped.

    The contract: step 6 only fires on commit success. If the
    commit fails (e.g. pre-commit hook, identity mismatch), the
    user's prior dirty tree state must remain in the stash list
    for manual recovery, not silently dropped.
    """
    worktree = tmp_path / "worktree"
    main_checkout = tmp_path / "main"
    worktree.mkdir()
    main_checkout.mkdir()

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.read_review_state",
        lambda *a, **kw: {},
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda worktree_root: main_checkout,
    )

    call_sequence: list[tuple[list[str], _FakeProc]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        if cmd[:3] == ["git", "status", "--porcelain"]:
            proc = _FakeProc(returncode=0, stdout="M  polluted_file.py\n", stderr="")
        elif cmd[:3] == ["git", "stash", "push"]:
            proc = _FakeProc(returncode=0, stdout="", stderr="")
        elif cmd[:2] == ["git", "commit"]:
            # Commit fails — simulate pre-commit hook rejection.
            proc = _FakeProc(
                returncode=1,
                stdout="",
                stderr="commit blocked by pre-commit hook\n",
            )
        elif cmd[:2] == ["git", "symbolic-ref"]:
            # HEAD is attached to a branch.
            proc = _FakeProc(returncode=0, stdout="main\n", stderr="")
        else:
            proc = _FakeProc(returncode=0, stdout="", stderr="")
        call_sequence.append((cmd, proc))
        return proc

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    rc, stderr = run_squash_merge(worktree, "main", "feature-x")
    assert rc == 1, f"expected commit-failure rc=1, got {rc}"
    assert "commit blocked" in stderr

    # Stash push happened; stash pop did NOT.
    argvs = [c for c, _ in call_sequence]
    stash_pushes = [c for c in argvs if c[:3] == ["git", "stash", "push"]]
    stash_pops = [
        c for c in argvs if c[:2] == ["git", "stash"] and len(c) == 3 and c[2] == "pop"
    ]
    assert len(stash_pushes) == 1, (
        f"expected exactly one stash push; got {len(stash_pushes)}"
    )
    assert stash_pops == [], (
        f"stash pop must NOT fire on commit failure; got {stash_pops}"
    )


def test_find_main_checkout_path_returns_none_when_no_main_branch(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """No worktree has ``main`` checked out → return None.

    Squash-merge can only land where a real ``main`` branch is
    checked out. A bare repo, a repo where main is detached, or a
    repo with no main at all returns None and the pipeline surfaces
    EXIT_REBASE_CONFLICT.
    """
    worktree = tmp_path / "worktree"
    worktree.mkdir()

    # Simulate `git worktree list --porcelain` output with no main branch.
    porcelain = (
        f"worktree {tmp_path / 'worktree'}\n"
        "HEAD abc123\n"
        "detached\n"
        f"worktree {tmp_path / 'other'}\n"
        "HEAD def456\n"
        "branch refs/heads/feature\n"
    )

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        return _FakeProc(returncode=0, stdout=porcelain, stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    result = _find_main_checkout_path(worktree)
    assert result is None


def test_find_main_checkout_path_returns_main_checkout_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Finds the worktree whose branch is ``refs/heads/main``."""
    worktree = tmp_path / "worktree"
    main_path = tmp_path / "main"
    other_path = tmp_path / "other"

    porcelain = (
        f"worktree {main_path}\n"
        "HEAD aaa111\n"
        "branch refs/heads/main\n"
        f"worktree {other_path}\n"
        "HEAD bbb222\n"
        "branch refs/heads/feature\n"
        f"worktree {worktree}\n"
        "HEAD ccc333\n"
        "branch refs/heads/fix/squash-merge-local-main\n"
    )

    def fake_run(cmd: list[str], **kwargs: object) -> _FakeProc:
        return _FakeProc(returncode=0, stdout=porcelain, stderr="")

    monkeypatch.setattr("mahavishnu.core.merge_to_main.subprocess.run", fake_run)

    result = _find_main_checkout_path(worktree)
    assert result == main_path


# Helper subprocess result class used by the consolidation-gate tests.
class _FakeProc:
    def __init__(
        self,
        returncode: int = 0,
        stdout: str = "",
        stderr: str = "",
    ) -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def _fake_subprocess(
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
    branch_probe_rc: int = 0,
) -> _FakeProc:
    """Returns a single _FakeProc; tests that need branching
    behavior should define their own fake_run instead."""
    return _FakeProc(returncode=returncode, stdout=stdout, stderr=stderr)


def test_run_pipeline_provisions_a_pool_that_can_isolate(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The pipeline supplies the capability its own dispatch needs.

    Isolation needs a pool whose worker session starts in the
    worktree, and only a one-shot SHELL worker does that. The
    auto-spawned pool is a pre-spawned shepherd pool, which cannot,
    so without this the dispatch finds no pool able to honour the
    directory and the merge stops at stage 2 with an instruction to
    spawn one by hand.
    """
    provisioned: list[bool] = []

    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: provisioned.append(True) or True,
    )
    _stub_helpers_for_pipeline(
        monkeypatch,
        verdicts=[
            {"agent": "python-pro", "decision": "pass", "note": "ok"},
            {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
            {
                "agent": "performance-review-specialist",
                "decision": "pass",
                "note": "ok",
            },
        ],
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")

    assert rc == EXIT_OK
    assert provisioned == [True], "the review pool was never provisioned"


def test_run_pipeline_stops_when_the_review_pool_cannot_be_provisioned(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A provisioning failure is reported as itself.

    Without this the dispatch fails with the router's generic message,
    whose remedy -- spawn a pool named ``merge-review`` -- is a no-op
    when a pool of that name already exists in the wrong form. The
    operator would be sent to do something that changes nothing.
    """
    dispatched: list[bool] = []

    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: False,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_review",
        lambda *args, **kwargs: dispatched.append(True) or [],
    )
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[])

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")

    # The review never ran, so the code says that. The review-failure
    # code means the review completed and did not approve.
    assert rc == EXIT_REVIEW_UNAVAILABLE
    assert dispatched == [], "the review must not be dispatched"


def test_run_pipeline_reports_a_missing_main_checkout_as_an_unavailable_review(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Stage 2 could not run, so it is an unavailable review.

    The rebase-conflict code means "stage 4 could not land the merge",
    and reporting that here sent the operator looking for a conflict
    that does not exist. The review-failure code is no better: it
    means the review completed and did not approve, and no reviewer
    was asked. The unavailable code says the review never happened.
    """
    # The stub comes FIRST: it patches ``_find_main_checkout_path`` to
    # return a Path, and ``monkeypatch.setattr`` is last-write-wins. With
    # the order reversed, the stub replaced the ``None`` this test is
    # about and the review ran against ``/tmp/review-repo`` instead —
    # the test still passed, but for the wrong reason: an empty
    # verdict list also aggregates to a review failure.
    _stub_helpers_for_pipeline(monkeypatch, verdicts=[])
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main._find_main_checkout_path",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_review_dispatcher.ensure_review_pool",
        lambda *args, **kwargs: True,
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="main")

    assert rc == EXIT_REVIEW_UNAVAILABLE
    assert rc != EXIT_REBASE_CONFLICT
    # The exit code alone does not identify the branch: the review
    # fails for several reasons. The diagnostic names this one.
    assert "cannot locate the main checkout" in capsys.readouterr().err


def test_the_pipeline_hands_the_base_to_both_stages(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The resolved base reaches the stages, not a fixed ``main``.

    The stage-level guards stop one hop short of the pipeline itself:
    nothing pinned the hop from the resolved base into the two stage
    call sites, so hardcoding ``"main"`` there would have left the
    suite green while the pipeline judged the wrong trunk.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {"agent": "performance-review-specialist", "decision": "pass", "note": "ok"},
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    seen: dict[str, str] = {}

    def _check(root: Path, base: str) -> str | None:
        seen["check"] = base
        return None

    def _squash(root: Path, base: str, branch: str) -> tuple[int, str]:
        seen["squash"] = base
        return (0, "")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.check_execution_index_current",
        _check,
    )
    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_squash_merge",
        _squash,
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="release/2.0")

    assert rc == EXIT_OK
    assert seen["check"] == "release/2.0"
    assert seen["squash"] == "release/2.0"


def test_resolve_local_branch_normalises_a_full_ref(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A base spelled as a full ref resolves to the branch it names.

    Stage 4 checks the base out **by name** in the main checkout, and
    ``git checkout refs/heads/main`` leaves a DETACHED HEAD -- the
    squash lands on a floating ref, ``main`` never moves, and stage 5
    pushes a ``main`` that does not contain the work, while the
    pipeline reports success. Normalising here keeps every consumer in
    agreement about what the base is.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    _init_repo(repo)
    monkeypatch.chdir(tmp_path)

    assert _resolve_local_branch("refs/heads/main", repo) == "main"
    assert _resolve_local_branch("refs/remotes/origin/main", repo) == "main"
    assert _resolve_local_branch("origin/main", repo) == "main"
    assert _resolve_local_branch("main", repo) == "main"


def test_the_pipeline_normalises_a_full_ref_base(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A full-ref base reaches the stages as the branch it names.

    The spellings are interchangeable to the operator, so the pipeline
    has to agree on one of them before stage 4 checks the base out.
    """
    verdicts = [
        {"agent": "python-pro", "decision": "pass", "note": "ok"},
        {"agent": "critical-audit-specialist", "decision": "pass", "note": "ok"},
        {"agent": "performance-review-specialist", "decision": "pass", "note": "ok"},
    ]
    _stub_helpers_for_pipeline(monkeypatch, verdicts=verdicts)
    seen: dict[str, str] = {}

    def _squash(root: Path, base: str, branch: str) -> tuple[int, str]:
        seen["squash"] = base
        return (0, "")

    monkeypatch.setattr(
        "mahavishnu.core.merge_to_main.run_squash_merge",
        _squash,
    )

    rc = run_pipeline(tmp_path, branch="feat-test", base="refs/heads/release/2.0")

    assert rc == EXIT_OK
    # Not "main": a guard that names the trunk this pipeline happens to
    # use cannot tell a normalisation from a hardcoded answer.
    assert seen["squash"] == "release/2.0"


class TestTheAttachmentProbeAgainstRealGit:
    """The probe's contract, pinned against git rather than a fake.

    The landing's central guard -- stage 4 verifying that its checkout
    left HEAD attached -- is exercised by the mock-based tests, and a
    mock cannot pin the probe's *contract*: drop ``--short`` from the
    argv and git prints ``refs/heads/main``, the branch is non-empty,
    the refusal never fires, and the squash lands on a floating ref.
    Every mock-based test still passes, because the fake answers any
    argv with the same string.

    So the contract is pinned here, against git itself.
    """

    def test_it_names_the_branch_when_head_is_attached(self, tmp_path: Path) -> None:
        _init_repo(tmp_path)

        state = _head_attachment(tmp_path)

        assert state.branch == "main"
        assert state.detached is False

    def test_it_reports_a_detached_head(self, tmp_path: Path) -> None:
        """A tag is not a branch, and checking one out detaches HEAD."""
        _init_repo(tmp_path)
        _git(tmp_path, "tag", "v1")
        _git(tmp_path, "checkout", "v1")

        state = _head_attachment(tmp_path)

        assert state.branch is None
        assert state.detached is True

    def test_it_cannot_tell_in_a_directory_that_is_not_a_repository(
        self, tmp_path: Path
    ) -> None:
        state = _head_attachment(tmp_path)

        assert state.branch is None
        assert state.detached is False

    def test_short_is_what_makes_the_answer_a_branch_name(self, tmp_path: Path) -> None:
        """Without ``--short`` git answers with a ref, not a branch name.

        ``refs/heads/main`` is not a name the landing can check out, and
        a probe that returned it would read as "attached to a branch"
        when it is really answering with a ref.
        """
        _init_repo(tmp_path)

        assert _git(tmp_path, "symbolic-ref", "--quiet", "HEAD") == "refs/heads/main"
        assert _git(tmp_path, "symbolic-ref", "--quiet", "--short", "HEAD") == "main"

    def test_checking_out_a_remote_tracking_ref_detaches_head(
        self, tmp_path: Path
    ) -> None:
        """``origin/main`` is not a branch name, and checking it detaches.

        git's DWIM attaches a local branch only for a **short** name:
        ``git checkout main`` creates one, while ``git checkout
        origin/main`` names the remote-tracking ref outright and leaves
        HEAD detached. The refusal message says so, and this pins the
        fact it rests on.
        """
        _init_repo(tmp_path)
        _git(tmp_path, "checkout", "-q", "--detach")
        _git(tmp_path, "branch", "-D", "main")

        _git(tmp_path, "checkout", "origin/main")

        state = _head_attachment(tmp_path)
        assert state.detached is True
