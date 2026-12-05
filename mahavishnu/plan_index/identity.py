"""A repository's own name, read from the repository.

The fleet has two names for a repository, and they are not the same
string: the **ecosystem manifest** names it (``mahavishnu``,
``akosha``), and the **git remote** points at it
(``https://github.com/lesleslie/mahavishnu``). The manifest name is the
corpus's namespace -- it is how a ``blocks_on`` or ``related_plans``
target spells a sibling repository's plan -- and the remote URL is an
*identity input*: the plan id is derived from it, so it cannot be
changed to a friendlier name without minting new ids for every plan in
the fleet.

This module answers a third question, which the other two cannot: what
is this repository called **in its own tracked metadata**. The answer
is the ``[project] name`` in ``pyproject.toml``, with the directory name
as the fallback for a checkout that has none.

That answer is stable in a way the other two are not. The manifest name
is a convention; the remote URL needs a remote. The project name is
tracked, so it is the same on every machine, for every clone, and for
every worktree -- which is what makes it usable as the scope of a plan
id when the repository has no remote at all.
"""

from __future__ import annotations

import tomllib
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

__all__ = [
    "canonical_repo_name",
    "package_name",
]


def package_name(repo_root: Path) -> str | None:
    """The repository's name from its ``pyproject.toml``, if it has one.

    ``None`` means the file is absent, unreadable, malformed, or carries
    no ``[project] name`` -- which is different from a repository whose
    name disagrees with the manifest's.
    """
    try:
        data = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    except OSError, tomllib.TOMLDecodeError:
        return None
    project = data.get("project")
    if not isinstance(project, dict):
        return None
    name = project.get("name")
    if isinstance(name, str) and name.strip():
        return name.strip()
    return None


def canonical_repo_name(repo_root: Path) -> str:
    """The repository's canonical name, independent of the checkout's directory.

    The bundle ids, the blocker resolution and the rendered reasons are
    all keyed by repository name, and the name is written into the
    document. So a name taken from the *directory* would make the
    tracked index depend on where it was generated: a worktree, or a
    clone under any other name, would render a different document, and
    ``--check`` would report staleness that no corpus change caused.

    ``pyproject.toml`` carries the name in tracked metadata, and it
    matches the ecosystem manifest's name for every repository in the
    fleet. The directory name is the fallback for a checkout with no
    ``pyproject.toml``.
    """
    return package_name(repo_root) or repo_root.name
