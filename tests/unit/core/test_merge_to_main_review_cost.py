"""The merge pipeline's review-cost pre-flight, and its pipeline termination.

**Why this exists.** The ensemble review is the pipeline's most expensive
stage: three specialist reviewers, roughly $45 and forty minutes. The
diff those reviewers are shown is ``git diff base...branch`` -- the
three-dot form, which diffs from the MERGE-BASE. So when a branch's
content already reached ``base`` by another route (a squash merge, or a
sibling branch landing the same work), the review is handed the
branch's original diff again and asked to judge code that is already on
the base. On 2026-12-19 a ``--review default`` pipeline was still
running 52 minutes after its branch had landed, reviewing a 978-line
diff of work that was already on ``main``.

Two mechanisms answer that:

  - the PRE-FLIGHT asks whether the merge would change anything, and
    skips the review when it would not; and
  - the TERMINATION stops any other pipeline still running for a branch
    once that branch lands.

**Why a fixture repository.** These tests need a repository whose
branches are in known relationships -- one already merged, one with
real work -- and the live repository's branches are neither stable nor
machine-independent. The fixture builds them.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

from mahavishnu.core.merge_to_main import (
    EXIT_NOTHING_TO_LAND,
    _merge_tree_result,
    _merge_would_change_anything,
    _terminate_stale_pipelines_for_branch,
)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


@pytest.fixture
def repo_with_branches(tmp_path: Path) -> Path:
    """A repository with one branch already merged and one with real work."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "Test")

    (repo / "base.txt").write_text("base\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")

    # A branch whose content lands on main: the same tree, reached twice.
    _git(repo, "checkout", "-q", "-b", "already-merged")
    (repo / "merged.txt").write_text("merged\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "the work")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "merge", "-q", "--ff-only", "already-merged")
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    (repo / "merged.txt").write_text("merged\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "the work, landed by another route")
    _git(repo, "branch", "-f", "already-merged", "HEAD")

    # A branch with real work that is NOT on main.
    _git(repo, "checkout", "-q", "-b", "real-work")
    (repo / "new.txt").write_text("new\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "real work")

    return repo


class TestThePreFlightProbe:
    """The probe must answer three questions correctly."""

    def test_a_branch_already_on_the_base_would_change_nothing(
        self, repo_with_branches: Path
    ) -> None:
        """The whole point: content already on the base is not reviewed.

        The branch's commits are still there, so a three-dot diff still
        shows them -- but the merge would land nothing, so there is
        nothing to judge.
        """
        assert (
            _merge_would_change_anything(repo_with_branches, "main", "already-merged")
            is False
        )

    def test_a_branch_with_real_work_would_change_something(
        self, repo_with_branches: Path
    ) -> None:
        """Real work must still be reviewed."""
        assert (
            _merge_would_change_anything(repo_with_branches, "main", "real-work")
            is True
        )

    def test_a_branch_that_does_not_exist_cannot_be_answered(
        self, repo_with_branches: Path
    ) -> None:
        """An unanswerable probe is ``None``, and ``None`` must not skip the review.

        The caller proceeds with the review when the probe cannot tell.
        A probe that cannot answer is not a reason to skip the stage --
        that would make an unreadable probe silently drop a review.
        """
        assert (
            _merge_would_change_anything(repo_with_branches, "main", "no-such-branch")
            is None
        )


class TestTheMergeTreeResult:
    """``merge-tree`` exits 1 on a conflict and still prints the tree."""

    def test_a_conflicting_merge_still_yields_its_tree(self, tmp_path: Path) -> None:
        """The tree is readable even when the merge conflicts.

        ``git merge-tree --write-tree`` exits 1 when the merge has
        conflicts, and the generic git helper treats a non-zero exit as
        "could not answer". A conflicting branch is exactly the branch
        that most needs a review, so it must not look unanswerable.
        """
        repo = tmp_path / "conflicting"
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.email", "t@example.com")
        _git(repo, "config", "user.name", "Test")
        (repo / "f.txt").write_text("one\n")
        _git(repo, "add", ".")
        _git(repo, "commit", "-qm", "base")

        _git(repo, "checkout", "-q", "-b", "side")
        (repo / "f.txt").write_text("side\n")
        _git(repo, "commit", "-qam", "side change")

        _git(repo, "checkout", "-q", "main")
        (repo / "f.txt").write_text("main\n")
        _git(repo, "commit", "-qam", "main change")

        tree = _merge_tree_result(repo, "main", "side")
        assert tree is not None, "a conflicting merge still computes a tree"
        assert len(tree) == 40, "a git tree hash is 40 hex characters"


class TestThePipelineTermination:
    """A pipeline that outlives its merge must be stopped."""

    @staticmethod
    def _stand_in(marker: str) -> subprocess.Popen[bytes]:
        """A live process whose command line carries ``marker``.

        ``sleep`` rejects the extra arguments and exits, and ``sh -c``
        replaces its own argv with the command it runs -- so neither
        shows the marker in ``ps``. A Python interpreter keeps its own
        argv, so the marker is visible exactly as a real pipeline's
        would be.
        """
        return subprocess.Popen(  # nosec B603 — argv-list, no shell
            [
                sys.executable,
                "-c",
                "import time; time.sleep(30)",
                "merge_to_main",
                *marker.split(),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def test_a_pipeline_for_the_branch_is_signalled(self) -> None:
        """The signal goes to a process whose command names this branch."""
        branch = f"test-branch-{os.getpid()}"
        stand_in = self._stand_in(f"--branch {branch}")
        try:
            signalled = _terminate_stale_pipelines_for_branch(branch)
            assert stand_in.pid in signalled, (
                "the process naming this branch must be signalled"
            )
        finally:
            stand_in.kill()
            stand_in.wait(timeout=5)

    def test_a_process_for_another_branch_is_left_alone(self) -> None:
        """A pipeline landing a DIFFERENT branch may still be doing useful work."""
        other = self._stand_in(f"--branch other-{os.getpid()}")
        try:
            signalled = _terminate_stale_pipelines_for_branch(
                f"unrelated-{os.getpid()}"
            )
            assert other.pid not in signalled
        finally:
            other.kill()
            other.wait(timeout=5)

    def test_the_calling_process_is_never_signalled(self) -> None:
        """A pipeline must not terminate itself."""
        signalled = _terminate_stale_pipelines_for_branch(
            f"self-{os.getpid()}", keep_pid=os.getpid()
        )
        assert os.getpid() not in signalled


class TestTheNothingToLandExitCode:
    """The outcome is distinct: nothing to land is not a failure."""

    def test_the_exit_code_is_distinct_from_a_review_failure(self) -> None:
        """A caller can tell 'nothing to land' from 'the review refused'."""
        from mahavishnu.core.merge_to_main import EXIT_REVIEW_FAILURE

        assert EXIT_NOTHING_TO_LAND != EXIT_REVIEW_FAILURE
        assert EXIT_NOTHING_TO_LAND == 7
