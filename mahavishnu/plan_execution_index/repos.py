"""Cross-repo discovery for the fleet-wide plan execution index.

The advisory index reads a corpus through ``discover_records(repo_root)``,
which already takes a repo root, so a cross-repo view needs nothing from
the plan store: this module only answers "which repo roots are on this
machine?".

The source of truth is the ecosystem manifest (``settings/ecosystem.yaml``),
whose ``repos:`` list gives each repository a ``name`` and an absolute
``path``.

Two rules govern the result:

- The manifest catalogues the fleet; it does not claim every member is
  present here. A repo whose ``path`` does not exist on this machine is
  **skipped, not an error**.
- The result preserves the manifest's order, so a fleet view rendered
  from one manifest is reproducible.

Everything here degrades to an empty list rather than raising. The fleet
view is an operator convenience layered on top of the single-repo index;
a missing, unreadable, or malformed manifest must not take the tracked
index down with it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import yaml

from mahavishnu.plan_index.identity import canonical_repo_name as _canonical_repo_name
from mahavishnu.plan_index.identity import package_name

if TYPE_CHECKING:
    from collections.abc import Sequence

__all__ = [
    "MANIFEST_RELATIVE_PATH",
    "RepoRoot",
    "canonical_repo_name",
    "discover_repo_roots",
    "manifest_repo_names",
    "package_name",
]

#: The ecosystem manifest inside a repository, relative to its root.
#: The manifest is tracked, so the names it carries are the same on
#: every machine that has the repository -- which is what makes a count
#: derived from it a fact rather than an observation.
MANIFEST_RELATIVE_PATH: Final[str] = "settings/ecosystem.yaml"


@dataclass(frozen=True, slots=True)
class RepoRoot:
    """A repository root that exists on this machine.

    ``name`` is the manifest's repo name (the fleet-wide view's row
    label); ``path`` is the resolved location of the repo on disk.
    """

    name: str
    path: Path


def discover_repo_roots(
    manifest: Path,
    *,
    only: Sequence[str] | None = None,
) -> list[RepoRoot]:
    """Read the ecosystem manifest and return the repo roots to index.

    Only repos whose ``path`` exists on disk are returned. A repo listed
    in the manifest but not cloned is skipped, not an error: the
    manifest catalogues the fleet, it does not claim every member is
    present on this machine.

    ``only`` selects an explicit subset by repo name; ``only=None`` means
    every present repo. The result keeps the manifest's order whichever
    subset is asked for, so the fleet view is reproducible.

    A missing, unreadable, or malformed manifest, or a ``repos:`` value
    that is not a list, yields an empty list -- never an exception.
    """
    entries = _manifest_entries(manifest)
    if entries is None:
        return []

    selected = None if only is None else set(only)
    roots: list[RepoRoot] = []
    for entry in entries:
        root = _repo_root(entry, manifest)
        if root is None:
            continue
        if selected is not None and root.name not in selected:
            continue
        roots.append(root)
    return roots


def _manifest_entries(manifest: Path) -> list[object] | None:
    """Return the manifest's raw ``repos:`` entries, or None if unusable."""
    try:
        raw = manifest.read_text(encoding="utf-8")
    except OSError, UnicodeDecodeError:
        return None

    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError:
        return None

    if not isinstance(data, dict):
        return None

    repos = data.get("repos")
    if not isinstance(repos, list):
        return None
    return repos


def _repo_root(entry: object, manifest: Path) -> RepoRoot | None:
    """Build a ``RepoRoot`` from one manifest entry, or None if unusable.

    An entry that is not a mapping, or that lacks a usable ``name`` or
    ``path``, is skipped -- one bad entry must not lose the whole fleet.
    """
    if not isinstance(entry, dict):
        return None

    name = entry.get("name")
    raw_path = entry.get("path")
    if not isinstance(name, str) or not name.strip():
        return None
    if not isinstance(raw_path, str) or not raw_path.strip():
        return None

    try:
        path = Path(raw_path).expanduser()
    except RuntimeError:
        # No home directory to expand "~" against; treat the entry as unusable.
        return None
    if not path.is_absolute():
        path = manifest.parent / path
    if not path.is_dir():
        return None
    return RepoRoot(name=name, path=path)


def manifest_repo_names(repo_root: Path) -> frozenset[str] | None:
    """The repository names the ecosystem manifest names, if it has one.

    The manifest is tracked, so the set of names it carries is the same
    on every machine that has the repository. That matters because a
    plan's ``implementation_repo`` may name something that is **not** a
    repository: a plan can carry a description in that field, deliberately,
    because naming the real repository would publish a name the plan
    exists to withhold. A name in the manifest is a repository; a name
    that is not is a description, and it names no repository that has
    to coordinate with anything.

    ``None`` means the repository carries no manifest, or the manifest
    cannot be read -- so the fleet's repository names are **unknown**.
    That is different from an empty set: unknown names must not make a
    plan look like it needs no coordination at all.
    """
    entries = _manifest_entries(repo_root / MANIFEST_RELATIVE_PATH)
    if entries is None:
        return None
    names: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        if isinstance(name, str) and name.strip():
            names.add(name.strip())
    return frozenset(names)


def canonical_repo_name(repo_root: Path) -> str:
    """The repository's canonical name, independent of the checkout's directory.

    Re-exported from :mod:`mahavishnu.plan_index.identity`, which owns
    the implementation: the plan index needs the same answer to scope a
    plan id, and one repository has one name.
    """
    return _canonical_repo_name(repo_root)
