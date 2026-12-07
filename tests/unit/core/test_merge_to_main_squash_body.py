"""The squash commit is the last place the reasoning can live.

A squash collapses the branch into one commit, and the ephemeral branch
is pruned at cleanup, so the squash commit's body is the only surviving
record of *why* a change landed. Taking the branch tip's message alone
would attribute the whole merge to its last commit.

These tests use real git repositories: what is under test is git's own
message handling — which commits ``base..branch`` names, what
``--no-merges`` excludes, and what ``git commit -m`` keeps verbatim.
"""

from __future__ import annotations

import os
import subprocess
from typing import TYPE_CHECKING

import pytest

from mahavishnu.core.merge_to_main import (
    MAX_SQUASH_BODY_BYTES,
    _squash_commit_body,
    run_squash_merge,
)

if TYPE_CHECKING:
    from pathlib import Path

MERGE_MESSAGE = "Merge branch 'side' into feat/x"
COMMENT_LINE = "# a line git must not strip"


def _git(repo: Path, *args: str, env: dict[str, str] | None = None) -> str:
    result = subprocess.run(  # nosec B603 — argv-list, no shell
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, **(env or {})},
    )
    return result.stdout


def _commit(repo: Path, date: str, *args: str) -> None:
    """Commit at an explicit date.

    ``git log`` orders by commit date, and the fixture's commits are
    created within one second of each other. Without pinned dates the
    "oldest first" assertion tests git's tie-break between equal
    timestamps rather than the body — and which way it breaks depends on
    the wall clock, so it passed once and failed the next run.
    """
    _git(
        repo,
        "commit",
        *args,
        env={"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date},
    )


@pytest.fixture
def repo_with_branch(tmp_path: Path) -> tuple[Path, Path]:
    """A main checkout plus a worktree whose branch has a merge commit.

    The squash-merge lands on ``main`` in the *main* checkout and finds
    that checkout through ``git worktree list``, so the test needs the
    same shape the pipeline sees in production: two worktrees of one
    repository, one of them on ``main``.
    """
    main_repo = tmp_path / "main"
    main_repo.mkdir()
    _git(main_repo, "init", "-q", "-b", "main", ".")
    _git(main_repo, "config", "user.email", "test@example.com")
    _git(main_repo, "config", "user.name", "Test")
    (main_repo / "tracked.txt").write_text("base\n")
    _git(main_repo, "add", "tracked.txt")
    _git(main_repo, "commit", "-qm", "base")

    worktree = tmp_path / "feature"
    _git(main_repo, "worktree", "add", "-b", "feat/x", str(worktree), "main")

    (worktree / "a.txt").write_text("a\n")
    _git(worktree, "add", "a.txt")
    _commit(
        worktree,
        "2026-01-01T00:00:01",
        "-qm",
        "first: the width",
        "-m",
        f"Why it changed.\n\n{COMMENT_LINE}",
    )

    (worktree / "b.txt").write_text("b\n")
    _git(worktree, "add", "b.txt")
    _commit(worktree, "2026-01-01T00:00:02", "-qm", "second: the gate")

    _git(worktree, "checkout", "-q", "-b", "side")
    (worktree / "c.txt").write_text("c\n")
    _git(worktree, "add", "c.txt")
    _commit(worktree, "2026-01-01T00:00:03", "-qm", "side: a helper")
    _git(worktree, "checkout", "-q", "feat/x")
    _git(worktree, "merge", "--no-ff", "-q", "-m", MERGE_MESSAGE, "side")

    return main_repo, worktree


class TestSquashCommitBody:
    """The body is the branch's messages, not its tip's message."""

    def test_carries_every_non_merge_message_oldest_first(
        self,
        repo_with_branch: tuple[Path, Path],
    ) -> None:
        _main_repo, worktree = repo_with_branch

        body = _squash_commit_body(worktree, "main", "feat/x")

        assert "first: the width" in body
        assert "second: the gate" in body
        assert "side: a helper" in body
        assert body.index("first: the width") < body.index("second: the gate")
        assert body.index("second: the gate") < body.index("side: a helper")

    def test_excludes_the_merge_commit(
        self,
        repo_with_branch: tuple[Path, Path],
    ) -> None:
        _main_repo, worktree = repo_with_branch

        body = _squash_commit_body(worktree, "main", "feat/x")

        assert MERGE_MESSAGE not in body

    def test_keeps_a_message_verbatim(
        self,
        repo_with_branch: tuple[Path, Path],
    ) -> None:
        _main_repo, worktree = repo_with_branch

        body = _squash_commit_body(worktree, "main", "feat/x")

        # A body copied through ``git log`` must not lose them: the
        # record is the author's text, not a re-cleaned version of it.
        # Whether they survive the *commit* is a separate question, and
        # ``test_the_landed_body_keeps_a_comment_line_under_cleanup_strip``
        # answers it — the answer depends on the cleanup mode, which is
        # why the pipeline now pins it.
        assert COMMENT_LINE in body

    def test_is_empty_when_the_branch_has_no_commits(
        self,
        repo_with_branch: tuple[Path, Path],
    ) -> None:
        main_repo, _worktree = repo_with_branch
        _git(main_repo, "branch", "feat/empty", "main")

        assert _squash_commit_body(main_repo, "main", "feat/empty") == ""

    def test_falls_back_to_the_subject_when_the_body_is_too_large(
        self,
        repo_with_branch: tuple[Path, Path],
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        _main_repo, worktree = repo_with_branch
        (worktree / "big.txt").write_text("big\n")
        _git(worktree, "add", "big.txt")
        _git(
            worktree,
            "commit",
            "-qm",
            "big: " + "x" * (MAX_SQUASH_BODY_BYTES + 1024),
        )

        assert _squash_commit_body(worktree, "main", "feat/x") == ""
        assert "over the" in capsys.readouterr().err

    def test_returns_empty_when_git_cannot_be_run(
        self,
        repo_with_branch: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        """An OSError here would abandon a staged squash in a shared checkout.

        The body is built after ``git merge --squash`` has staged changes
        in the main checkout, so this path must return rather than raise.
        """
        _main_repo, worktree = repo_with_branch

        def _unavailable(*_args: object, **_kwargs: object) -> None:
            msg = "git not found"
            raise OSError(msg)

        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.subprocess.run",
            _unavailable,
        )

        assert _squash_commit_body(worktree, "main", "feat/x") == ""
        assert "squash body unavailable" in capsys.readouterr().err

    def test_does_not_raise_on_an_undecodable_message(
        self,
        repo_with_branch: tuple[Path, Path],
    ) -> None:
        """A commit stored under a non-UTF-8 encoding must not break the merge.

        git transcodes a message into ``i18n.commitEncoding``, so a
        latin-1 file committed under the default UTF-8 setting never
        reaches the log as an invalid byte — which is why the naive
        version of this test passes for the wrong reason. Under ``latin1``
        the raw byte survives, and ``subprocess.run(text=True)`` then
        raises ``UnicodeDecodeError`` — a ``ValueError``, not an
        ``OSError`` — escaping into ``run_squash_merge`` with the squash
        already staged in the shared main checkout.
        """
        _main_repo, worktree = repo_with_branch
        _git(worktree, "config", "i18n.commitEncoding", "latin1")
        (worktree / "latin1.txt").write_text("x\n")
        _git(worktree, "add", "latin1.txt")
        # The invalid byte is built from parts: a literal word here is
        # rewritten by codespell's write-changes hook (it "corrected" an
        # earlier version of this line), and the assertion would follow it.
        (worktree / "msg.bin").write_bytes(b"latin1: " + bytes([0xE9]) + b"\n")
        _git(worktree, "commit", "-q", "-F", "msg.bin")

        body = _squash_commit_body(worktree, "main", "feat/x")

        assert "latin1: " in body
        assert "�" in body


class TestTheLandedCommitCarriesTheBody:
    """The subject stays the machine contract; the body rides along."""

    def test_the_squash_commit_on_main_keeps_the_branch_messages(
        self,
        repo_with_branch: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        main_repo, worktree = repo_with_branch

        # The execution-index check is not what this test is about, and
        # the fixture is a repository that has no index to judge: the
        # check fails closed, so it is stubbed here rather than modelled.
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.check_execution_index_current",
            lambda _root, _base: None,
        )

        rc, stderr = run_squash_merge(worktree, "main", "feat/x")

        assert rc == 0, stderr

        message = _git(main_repo, "log", "-1", "--format=%B", "main")
        assert message.splitlines()[0] == "merge: feat/x -> main"
        assert "first: the width" in message
        assert "second: the gate" in message

    def test_the_landed_body_keeps_a_comment_line_under_cleanup_strip(
        self,
        repo_with_branch: tuple[Path, Path],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A ``#`` line survives whatever cleanup the operator configured.

        ``git commit -m`` cleans with ``whitespace`` by default, which
        leaves comment lines alone. An operator who set
        ``commit.cleanup=strip`` gets them stripped instead, and the
        permanent record would silently lose a line the branch's author
        wrote — so the pipeline pins the mode rather than inheriting it.
        """
        main_repo, worktree = repo_with_branch
        _git(main_repo, "config", "commit.cleanup", "strip")
        monkeypatch.setattr(
            "mahavishnu.core.merge_to_main.check_execution_index_current",
            lambda _root, _base: None,
        )

        rc, stderr = run_squash_merge(worktree, "main", "feat/x")

        assert rc == 0, stderr
        assert COMMENT_LINE in _git(main_repo, "log", "-1", "--format=%B", "main")
