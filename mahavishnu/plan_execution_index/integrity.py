"""Hold the corpus to what git tracks, and refuse to render an incomplete one.

The corpus walk reads the *worktree* and filters it by what git tracks.
Two disagreements between the worktree and git corrupt the tracked
index, in opposite directions, and neither shows up as an error:

- a tracked plan that was deleted from the worktree without staging the
  deletion is simply not found by the walk. The renderer sees a smaller
  corpus, ``--check`` calls the document stale, and a write overwrites
  the tracked index with the smaller corpus and exits 0;
- a tracked plan the walk found but could not read is dropped by the
  record builder with no trace.

Both are the same defect: **the index claimed to describe the tracked
corpus while describing something smaller.** A smaller ranking with no
word of what was left out is exactly what a reader cannot detect, so the
answer here is to refuse. :func:`verify_corpus` compares every tracked
candidate against the records the walk produced and names the first
paths that do not line up.

A genuinely empty corpus is not corruption. It has no tracked candidates,
so there is nothing to disagree with, and it passes -- "every plan has
shipped" and "the walk lost the plans" are told apart by git's own list,
not by the size of the answer.

The same git list answers a second question deterministically: whether a
``blocks_on`` target exists *anywhere* in the repository, archived or
not (see :class:`~mahavishnu.plan_execution_index.dependencies.Corpus`).
Asking the disk instead makes the answer depend on gitignored files --
``.archive/`` is ignored -- so the tracked document would change with
the machine that rendered it.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
import subprocess
from typing import TYPE_CHECKING

from mahavishnu.plan_index.cron_core import (
    _EXCLUDED_DIR_NAMES,
    _EXCLUDED_FILE_NAMES,
)

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

__all__ = [
    "CorpusIntegrityError",
    "corpus_candidates",
    "tracked_corpus_paths",
    "verify_corpus",
]

#: Seconds git gets to list the tracked files. Matches the corpus walk's
#: own fork, so the two cannot disagree about whether git was slow.
_GIT_TIMEOUT_SECONDS = 15

#: How many offending paths one message names. A wholesale deletion should
#: not print a thousand lines; the count says how many were left out.
_MAX_NAMED_PATHS = 8


class CorpusIntegrityError(Exception):
    """The walk did not produce the corpus git tracks.

    ``paths`` are the offending documents, namespaced ``<repo>/<path>``
    the way the rest of the corpus names a document, so a fleet view says
    WHICH repository. The message names them, because a caller that only
    prints the exception must still tell the operator what to fix.
    """

    def __init__(self, paths: Sequence[str], detail: str) -> None:
        self.paths: tuple[str, ...] = tuple(paths)
        named = ", ".join(self.paths[:_MAX_NAMED_PATHS])
        more = (
            ""
            if len(self.paths) <= _MAX_NAMED_PATHS
            else f" (and {len(self.paths) - _MAX_NAMED_PATHS} more)"
        )
        super().__init__(f"{detail}: {named}{more}")


def tracked_corpus_paths(root: Path, dirs: Iterable[str]) -> frozenset[str] | None:
    """The repository-relative paths git tracks under ``docs/<dir>``.

    ``git ls-files`` reads the index, so a staged addition is tracked and
    a staged deletion is not -- git's own definition, and the one the
    corpus walk filters by.

    ``None`` means git could not answer. It is deliberately not an empty
    set: "nothing is tracked" and "git failed" must not look alike.
    """
    pathspecs = [f"docs/{name}" for name in dirs]
    if not pathspecs:
        return frozenset()
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z", "--", *pathspecs],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=_GIT_TIMEOUT_SECONDS,
            check=False,
        )
    except OSError, subprocess.TimeoutExpired:
        return None
    if result.returncode != 0:
        return None
    return frozenset(name for name in result.stdout.split("\0") if name)


def corpus_candidates(tracked: Iterable[str], dirs: Iterable[str]) -> list[str]:
    """The tracked documents the corpus walk is supposed to read.

    The walk's own exclusions apply -- an archive directory, a generated
    index -- because a tracked file the walk is *meant* to skip is not
    missing from the corpus, and aborting over it would be a false alarm
    of its own.
    """
    candidates: list[str] = []
    for name in dirs:
        prefix = f"docs/{name}/"
        for path in sorted(tracked):
            if not path.startswith(prefix) or not path.endswith(".md"):
                continue
            parts = PurePosixPath(path[len(prefix) :]).parts
            if parts[-1] in _EXCLUDED_FILE_NAMES:
                continue
            if any(part in _EXCLUDED_DIR_NAMES for part in parts):
                continue
            candidates.append(path)
    return candidates


def verify_corpus(
    repo_name: str,
    root: Path,
    dirs: Sequence[str],
    record_paths: Iterable[str],
    tracked: frozenset[str],
) -> None:
    """Raise unless every tracked candidate became a record.

    ``record_paths`` are the repository-relative paths of the records
    the walk produced. A candidate with no record is one of two things,
    and the message says which:

    - absent from the worktree -- a deletion nobody staged;
    - present but unreadable -- the record builder dropped it silently.

    Anything else that produces no record is also refused: the walk
    keeps documents with unmapped statuses, so a candidate that yields
    nothing was lost, and a lost document is not an exclusion.
    """
    seen = set(record_paths)
    missing: list[str] = []
    unreadable: list[str] = []
    lost: list[str] = []
    for path in corpus_candidates(tracked, dirs):
        if path in seen:
            continue
        namespaced = f"{repo_name}/{path}"
        target = root / path
        if not target.is_file():
            missing.append(namespaced)
            continue
        try:
            target.read_bytes()
        except OSError:
            unreadable.append(namespaced)
        else:
            lost.append(namespaced)
    # The deletion comes first: it is the one that destroys the tracked
    # document when a write goes ahead.
    if missing:
        raise CorpusIntegrityError(
            missing,
            "tracked by git but absent from the worktree -- the deletion is "
            "not staged. Stage it (git rm) or restore the file",
        )
    if unreadable:
        raise CorpusIntegrityError(
            unreadable, "tracked by git but unreadable, so it cannot be indexed"
        )
    if lost:
        raise CorpusIntegrityError(
            lost, "tracked by git but the corpus walk produced no record for it"
        )
