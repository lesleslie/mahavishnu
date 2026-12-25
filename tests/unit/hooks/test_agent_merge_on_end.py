"""Unit tests for the shared merge trigger ``mahavishnu.core.merge_hook``.

REQ-HOSTINT-001: the merge logic moved out of the host hook copies into
one host-neutral module; the Claude Code and Pax ``agent-merge-on-end.py``
files are thin adapters over ``python -m mahavishnu.core.merge_hook``.

Per spec §4.2 the trigger's primary skip condition (after the
``MAHAVISHNU_AUTO_MERGE`` env-var gate and the ``is_worktree`` check)
is the sticky-failure marker in ``.review-state.json``:

- ``test_is_sticky_failed_true_when_stage_failed_set`` — writes a
  review-state JSON with a non-null ``stage_failed`` and asserts the
  helper returns True.
- ``test_is_sticky_failed_false_when_marker_absent_or_clean`` — same
  fixture with the field absent (clean state) and asserts False.

Two more pin the push policy (2026-11-30): the trigger's argv carries
``--no-push``, so an unattended session end merges onto the local
``main`` and stops, and no force-push flag may ever appear in it.

The adapter tests prove the two host shims reach the shared module and
propagate its exit code, and that they stay thin (no merge logic).

The last test drives ``run_hook``, because the skip it pins only became
reachable in production when the generalist rotation landed the first
writer of ``.review-state.json``: it runs the real stage-2 write and the
real marker writer against a real worktree and asserts the trigger
invokes the pipeline for the first and not for the second.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Protocol, cast

import pytest

_ROOT = Path(__file__).resolve().parents[3]
_CLAUDE_ADAPTER = _ROOT / ".claude" / "hooks" / "agent-merge-on-end.py"
_PAX_ADAPTER = _ROOT / ".pax" / "hooks" / "agent-merge-on-end.py"


class MergeHook(Protocol):
    """The trigger surface these tests use."""

    def is_sticky_failed(self, worktree_path: str) -> bool: ...

    def _build_invoke_argv(self, worktree_path: str) -> list[str]: ...

    def run_hook(self, *, worktree_path: str, payload: dict[str, object]) -> int: ...

    subprocess: Any


@pytest.fixture
def hook_module() -> MergeHook:
    """Return the shared merge trigger module."""
    from mahavishnu.core import merge_hook

    return cast("MergeHook", merge_hook)


def _write_review_state(
    worktree_root: Path,
    *,
    stage_failed: str | None,
) -> Path:
    """Write ``.review-state.json`` with the given ``stage_failed`` field.

    Includes the minimal schema keys expected by spec §4.4 so a
    future enhancement that grows the helper (e.g. validating
    ``schema_version``) can be added without changing every call site.
    """
    payload = {
        "schema_version": 1,
        "ephemeral_branch": "test-branch",
        "base": "origin/main",
        "pre_rebase_base_sha": "b116d395",
        "stages_completed": ["stage_1_worktree"],
        "current_stage": "stage_6_cleanup",
        "stage_failed": stage_failed,
        "reviewers_invoked": [],
        "audit_log_path": None,
        "session_buddy_reflection_id": None,
    }
    target = worktree_root / ".review-state.json"
    target.write_text(json.dumps(payload))
    return target


# ── is_sticky_failed: positive case ─────────────────────────────────


def test_is_sticky_failed_true_when_stage_failed_set(
    tmp_path: Path,
    hook_module: MergeHook,
) -> None:
    """``.review-state.json`` with ``stage_failed="stage_6_cleanup"`` → True.

    Per spec §4.2 failure mode "Cleanup fails" → sticky marker →
    hook must NOT retry. This is the primary skip condition after
    the env-var gate and the ``is_worktree`` check.
    """
    _write_review_state(tmp_path, stage_failed="stage_6_cleanup")
    assert hook_module.is_sticky_failed(str(tmp_path)) is True


# ── is_sticky_failed: negative cases (absent + clean) ─────────────────


def test_is_sticky_failed_false_when_marker_absent_or_clean(
    tmp_path: Path,
    hook_module: MergeHook,
) -> None:
    """No marker file → False; clean state (stage_failed=None) → False.

    Covers both pre-merge (no marker file at all) and post-cleanup
    (marker file exists but ``stage_failed`` is null — the merge
    succeeded and cleaned up; subsequent SessionEnd calls should
    not be blocked).
    """
    # No marker file.
    assert hook_module.is_sticky_failed(str(tmp_path)) is False

    # Marker file exists but stage_failed is None.
    _write_review_state(tmp_path, stage_failed=None)
    assert hook_module.is_sticky_failed(str(tmp_path)) is False


# ── the hook merges but does not push ─────────────────────────────────


def test_invoke_argv_passes_no_push(hook_module: MergeHook) -> None:
    """The hook's argv carries ``--no-push``.

    The SessionEnd hook fires unattended, on every way a session ends,
    so it must not push to ``origin`` — that step is the operator's.
    Dropping the flag puts the push back on the unattended path, so
    this test fails if it is removed.
    """
    argv = hook_module._build_invoke_argv("/tmp/does-not-matter")

    assert "--no-push" in argv
    assert "mahavishnu.core.merge_to_main" in argv


def test_invoke_argv_carries_no_force_flags(hook_module: MergeHook) -> None:
    """No force-push flag may ever appear in the hook's argv.

    Belt-and-braces beside the decision doc's rule 2: the push command
    is a hard-coded string with no flags, and any flag in it would fail
    the multi-agent review.
    """
    argv = hook_module._build_invoke_argv("/tmp/does-not-matter")

    assert "--force" not in argv
    assert "--force-with-lease" not in argv
    assert "-f" not in argv


# ── the marker this phase activates makes the hook skip ───────────────


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True)


def _repo_with_worktree(tmp_path: Path) -> Path:
    """A real repository with a real worktree on ``feat-x``."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "--initial-branch=main")
    _git(repo, "config", "user.email", "les@wedgwoodwebworks.com")
    _git(repo, "config", "user.name", "les")
    (repo / "README.md").write_text("root\n")
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "chore: root")
    _git(repo, "branch", "feat-x")
    worktree = tmp_path / "wt"
    _git(repo, "worktree", "add", str(worktree), "feat-x")
    return worktree


class _SubprocessShim:
    """``subprocess`` with the pipeline invocation recorded instead of run."""

    TimeoutExpired = subprocess.TimeoutExpired
    CalledProcessError = subprocess.CalledProcessError
    CompletedProcess = subprocess.CompletedProcess

    def __init__(self) -> None:
        self.invoked: list[list[str]] = []

    def run(self, argv: list[str], **kwargs: object) -> Any:
        if "rev-parse" in argv:
            # ``is_worktree``'s own call, answered for real.
            return subprocess.run(
                argv, capture_output=True, text=True, check=True, timeout=5
            )
        self.invoked.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")


def test_the_hook_skips_a_worktree_only_once_the_marker_is_written(
    tmp_path: Path,
    hook_module: MergeHook,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Stage 2's write alone does not stop the hook; the marker does.

    Landing the generalist rotation made ``write_review_state`` live in
    production for the first time, and ``_write_sticky_failure_marker``
    returns early unless the state file already exists — so the marker
    now fires for the first time on a stage-4.5 hold-back, and from then
    on the SessionEnd hook skips the worktree until the user resolves it
    by hand. That is the designed behaviour of the decision doc; it had
    never actually happened before, so this pins it.

    Both writers are the real ones. The first half is the correction to
    the claim that the stage-2 write alone changes anything: it leaves
    ``stage_failed`` null, so the hook still invokes the pipeline.
    """
    from mahavishnu.core.merge_to_main import (
        _write_sticky_failure_marker,
        record_review_round,
    )

    worktree = _repo_with_worktree(tmp_path)
    shim = _SubprocessShim()
    monkeypatch.setattr(hook_module, "subprocess", shim)
    monkeypatch.setenv("MAHAVISHNU_AUTO_MERGE", "1")

    # Stage 2 wrote the review state: the hook still runs the pipeline.
    record_review_round(
        worktree,
        generalist="qa-strategist",
        ephemeral_branch="feat-x",
        base="main",
        current_stage="stage_2_review",
        reviewers_invoked=[],
    )
    assert hook_module.run_hook(worktree_path=str(worktree), payload={}) == 0
    assert len(shim.invoked) == 1, "the state file alone must not stop the hook"

    # Stage 4.5 held the push back and wrote the marker: the hook skips.
    _write_sticky_failure_marker(worktree, "feat-x", ["sibling"], ["abc1234"])
    assert hook_module.is_sticky_failed(str(worktree)) is True
    assert hook_module.run_hook(worktree_path=str(worktree), payload={}) == 0
    assert len(shim.invoked) == 1, "a sticky-failed worktree must not be retried"


# ── thin host adapters over the shared module ─────────────────────────


@pytest.mark.parametrize("adapter", [_CLAUDE_ADAPTER, _PAX_ADAPTER])
def test_adapter_forwards_payload_to_shared_trigger(adapter: Path) -> None:
    """Each host shim pipes stdin to merge_hook and returns its exit code."""
    env = {**os.environ, "MAHAVISHNU_AUTO_MERGE": "0"}
    result = subprocess.run(
        [sys.executable, str(adapter)],
        input=json.dumps({"cwd": "/tmp/does-not-matter", "session_id": "s1"}),
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=60,
    )

    assert result.returncode == 0
    assert "auto-merge disabled" in result.stderr


@pytest.mark.parametrize("adapter", [_CLAUDE_ADAPTER, _PAX_ADAPTER])
def test_adapter_stays_thin(adapter: Path) -> None:
    """The adapters carry no merge logic: fewer than 30 lines each."""
    assert len(adapter.read_text(encoding="utf-8").splitlines()) < 30


def test_module_entry_point_reads_stdin() -> None:
    """``python -m mahavishnu.core.merge_hook`` reads the payload on stdin."""
    env = {**os.environ, "MAHAVISHNU_AUTO_MERGE": "0"}
    result = subprocess.run(
        [sys.executable, "-m", "mahavishnu.core.merge_hook"],
        input=json.dumps({"cwd": "/tmp/does-not-matter"}),
        capture_output=True,
        text=True,
        check=False,
        env=env,
        timeout=60,
    )

    assert result.returncode == 0
    assert "auto-merge disabled" in result.stderr
