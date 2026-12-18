"""The tracked execution index must fail closed on an unfaithful corpus.

The corpus walk reads the worktree and filters it by what git tracks. Two
disagreements between the two used to corrupt the index without a word:

- an ignored ``.archive`` copy of a referenced plan changed how a
  ``blocks_on`` target was judged (the resolver asked the *disk*), so
  ``--check`` reported "stale" for a tree whose tracked content had not
  changed;
- a tracked plan deleted from the worktree without staging the deletion
  was not found by the walk, so a write exited 0 and overwrote the tracked
  index with a smaller corpus.

Every test here drives the public generator (``scripts/regenerate_execution_index.py``)
over a real, disposable git repository. Nothing hand-edits the tracked
index to make a test pass: the document under test is always the
generator's own output.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from mahavishnu.plan_execution_index.api import build_execution_index
from mahavishnu.plan_execution_index.integrity import (
    CorpusIntegrityError,
    corpus_candidates,
    verify_corpus,
)

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[3]
SCRIPT = REPO_ROOT / "scripts" / "regenerate_execution_index.py"

_GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


def _git(root: Path, *args: str) -> None:
    subprocess.run([*_GIT, *args], cwd=root, check=True, capture_output=True)


def _plan(
    root: Path, name: str, *, status: str = "draft", blocks_on: str | None = None
) -> Path:
    """Write one plan under ``docs/plans``."""
    path = root / "docs" / "plans" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    blocks = f"blocks_on:\n  - {blocks_on}\n" if blocks_on else ""
    path.write_text(
        "---\n"
        f"status: {status}\n"
        "role: implementation\n"
        "kind: plan\n"
        "date: 2026-01-01\n"
        "last_reviewed: 2026-01-01\n"
        f"topic: {path.stem}\n"
        f"title: {path.stem}\n"
        f"{blocks}"
        "---\n"
        f"\n# {path.stem}\n",
        encoding="utf-8",
    )
    return path


def _generate(root: Path, *flags: str) -> subprocess.CompletedProcess[str]:
    """Run the public generator over ``root``, writing to its tracked path."""
    return subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            *flags,
            "--repo-root",
            str(root),
            "--out",
            str(root / "docs" / "plans" / "EXECUTION_INDEX.md"),
        ],
        capture_output=True,
        text=True,
        cwd=REPO_ROOT,
        check=False,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository with two tracked plans, one blocked on a dangling target.

    ``a.md`` waits on ``docs/plans/old.md``, which exists nowhere: a
    dangling reference whose verdict depends on whether an archived copy
    is visible.
    """
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
    (root / ".gitignore").write_text("**/.archive/\n", encoding="utf-8")
    _plan(root, "a.md", blocks_on="docs/plans/old.md")
    _plan(root, "b.md")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")
    return root


def _index_text(root: Path) -> str:
    return (root / "docs" / "plans" / "EXECUTION_INDEX.md").read_text(encoding="utf-8")


class TestAnIgnoredArchiveCopyIsNotCorpus:
    def test_the_index_is_current_before_and_after_an_ignored_copy(
        self, repo: Path
    ) -> None:
        written = _generate(repo)
        assert written.returncode == 0, written.stderr
        assert "2 plans" in written.stdout
        assert _generate(repo, "--check").returncode == 0

        # The ignored copy that used to turn BROKEN into MISSING.
        archived = repo / "docs" / "plans" / ".archive" / "old.md"
        archived.parent.mkdir(parents=True)
        archived.write_text("---\nstatus: shipped\n---\n# old\n", encoding="utf-8")
        assert _git_status_is_clean_apart_from_the_index(repo)

        after = _generate(repo, "--check")
        assert after.returncode == 0, after.stdout + after.stderr

    def test_the_rendering_does_not_move_with_the_copy(self, repo: Path) -> None:
        assert _generate(repo).returncode == 0
        before = _index_text(repo)

        archived = repo / "docs" / "plans" / ".archive" / "old.md"
        archived.parent.mkdir(parents=True)
        archived.write_text("---\nstatus: shipped\n---\n# old\n", encoding="utf-8")
        assert _generate(repo).returncode == 0
        assert _index_text(repo) == before

    def test_a_tracked_archive_copy_does_count(self, repo: Path) -> None:
        """Tracked is the rule, not the directory name."""
        assert _generate(repo).returncode == 0
        before = _index_text(repo)

        archived = repo / "docs" / "plans" / ".archive" / "old.md"
        archived.parent.mkdir(parents=True)
        archived.write_text("---\nstatus: shipped\n---\n# old\n", encoding="utf-8")
        _git(repo, "add", "-f", str(archived))
        assert _generate(repo).returncode == 0
        assert _index_text(repo) != before, "a tracked archived plan is not dangling"


def _git_status_is_clean_apart_from_the_index(root: Path) -> bool:
    """The ignored copy leaves git's view of the tree untouched."""
    status = subprocess.run(
        ["git", "status", "--porcelain"],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return not [line for line in status.splitlines() if "EXECUTION_INDEX" not in line]


class TestADeletedTrackedPlanFailsClosed:
    def test_an_unstaged_deletion_aborts_the_write(self, repo: Path) -> None:
        assert _generate(repo).returncode == 0
        before = _index_text(repo)

        (repo / "docs" / "plans" / "b.md").unlink()
        result = _generate(repo)

        assert result.returncode == 2, result.stdout + result.stderr
        assert "docs/plans/b.md" in result.stderr
        assert "NOT written" in result.stderr
        assert _index_text(repo) == before, "the write overwrote the tracked index"

    def test_an_unstaged_deletion_aborts_the_check_too(self, repo: Path) -> None:
        assert _generate(repo).returncode == 0
        (repo / "docs" / "plans" / "b.md").unlink()

        result = _generate(repo, "--check")

        assert result.returncode == 2, result.stdout + result.stderr
        assert "docs/plans/b.md" in result.stderr

    def test_a_staged_deletion_is_a_legitimate_removal(self, repo: Path) -> None:
        assert _generate(repo).returncode == 0
        _git(repo, "rm", "--quiet", "docs/plans/b.md")

        result = _generate(repo)

        assert result.returncode == 0, result.stderr
        assert "1 plans" in result.stdout

    def test_the_api_reports_the_corpus_unavailable_and_names_the_path(
        self, repo: Path
    ) -> None:
        (repo / "docs" / "plans" / "a.md").unlink()

        result = build_execution_index(repo, repo_name="repo")

        assert result.corpus.available is False
        assert "repo/docs/plans/a.md" in result.corpus.reason
        assert "not staged" in result.corpus.reason
        assert result.ranked == ()

    def test_a_deleted_generated_index_or_archive_is_not_a_missing_plan(
        self, repo: Path
    ) -> None:
        """The walk is meant to skip these, so their absence is not corruption."""
        assert _generate(repo).returncode == 0
        archived = repo / "docs" / "plans" / ".archive" / "old.md"
        archived.parent.mkdir(parents=True)
        archived.write_text("---\nstatus: shipped\n---\n# old\n", encoding="utf-8")
        _git(repo, "add", "-f", str(archived))
        _git(repo, "add", "-A")
        _git(repo, "commit", "--quiet", "-m", "track")

        archived.unlink()
        (repo / "docs" / "plans" / "EXECUTION_INDEX.md").unlink()

        assert build_execution_index(repo, repo_name="repo").corpus.available


class TestAGenuinelyEmptyCorpusIsAccepted:
    def test_a_repository_with_no_plans_writes_an_empty_index(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "empty"
        root.mkdir()
        subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)

        result = _generate(root)

        assert result.returncode == 0, result.stdout + result.stderr
        assert "0 plans" in result.stdout

    def test_a_corpus_where_every_plan_has_shipped_is_not_corruption(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "shipped"
        root.mkdir()
        subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
        _plan(root, "done.md", status="shipped")
        _git(root, "add", "-A")

        result = build_execution_index(root, repo_name="shipped")

        assert result.corpus.available is True
        assert result.ranked == ()
        assert result.summary.total == 1

    def test_removing_the_last_plan_with_the_deletion_staged_is_accepted(
        self, tmp_path: Path
    ) -> None:
        root = tmp_path / "last"
        root.mkdir()
        subprocess.run(["git", "init", "--quiet"], cwd=root, check=True)
        _plan(root, "only.md")
        _git(root, "add", "-A")
        _git(root, "commit", "--quiet", "-m", "init")
        _git(root, "rm", "--quiet", "docs/plans/only.md")

        assert build_execution_index(root, repo_name="last").corpus.available

    def test_verify_accepts_no_candidates_at_all(self, tmp_path: Path) -> None:
        verify_corpus("r", tmp_path, ("plans",), [], frozenset())


@pytest.mark.skipif(
    not hasattr(os, "geteuid") or os.geteuid() == 0,
    reason="file permissions do not bind root",
)
class TestAnUnreadableTrackedCandidateAborts:
    @pytest.fixture
    def unreadable(self, repo: Path):
        path = repo / "docs" / "plans" / "b.md"
        path.chmod(0o000)
        yield path
        path.chmod(0o644)

    def test_the_write_aborts_naming_the_path(
        self, repo: Path, unreadable: Path
    ) -> None:
        assert unreadable.exists()
        result = _generate(repo)

        assert result.returncode == 2, result.stdout + result.stderr
        assert "docs/plans/b.md" in result.stderr
        assert "unreadable" in result.stderr
        assert not (repo / "docs" / "plans" / "EXECUTION_INDEX.md").exists()

    def test_the_check_aborts_naming_the_path(
        self, repo: Path, unreadable: Path
    ) -> None:
        assert unreadable.exists()
        result = _generate(repo, "--check")

        assert result.returncode == 2, result.stdout + result.stderr
        assert "docs/plans/b.md" in result.stderr

    def test_the_api_names_the_path(self, repo: Path, unreadable: Path) -> None:
        assert unreadable.exists()
        result = build_execution_index(repo, repo_name="repo")

        assert result.corpus.available is False
        assert "repo/docs/plans/b.md" in result.corpus.reason
        assert "unreadable" in result.corpus.reason


class TestTheCandidateSetFollowsTheWalksOwnRules:
    def test_exclusions_match_the_walk(self) -> None:
        tracked = {
            "docs/plans/a.md",
            "docs/plans/sub/b.md",
            "docs/plans/.archive/c.md",
            "docs/plans/archive/d.md",
            "docs/plans/EXECUTION_INDEX.md",
            "docs/plans/PLAN_INDEX.md",
            "docs/plans/notes.txt",
            "docs/specs/s.md",
            "docs/other/o.md",
        }
        assert corpus_candidates(tracked, ("plans", "specs")) == [
            "docs/plans/a.md",
            "docs/plans/sub/b.md",
            "docs/specs/s.md",
        ]

    def test_a_missing_candidate_names_every_path_and_counts_the_rest(
        self, tmp_path: Path
    ) -> None:
        tracked = frozenset(f"docs/plans/p{n}.md" for n in range(12))
        with pytest.raises(CorpusIntegrityError) as caught:
            verify_corpus("r", tmp_path, ("plans",), [], tracked)
        assert "r/docs/plans/p0.md" in str(caught.value)
        assert "and 4 more" in str(caught.value)
        assert len(caught.value.paths) == 12
