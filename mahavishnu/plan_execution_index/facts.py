"""Provenance-typed facts about one plan.

Two classes of fact exist in the plan corpus, and the difference decides
what each of them may be used for:

- **verified** -- parsed from the frontmatter, or computed from the tree.
  These are the plan's own declarations, and the store carries them.
- **advisory** -- scraped from the plan prose. A path written in a plan
  body may be aspirational, moved, or deleted, so an advisory fact may
  never drive a hard gate; it may only lower confidence or raise a
  "needs evidence" flag.

This module turns a store record plus the document body into one
:class:`PlanFacts` value. Every field but ``named_files`` and
``named_symbols`` is verified and comes from the record. Those two are
advisory: they are computed here, at index-build time, and are never
persisted to the store -- they are cheap to recompute and must not bloat
a live store.

The extractors read the plan's inline code spans, which is how plan prose
writes a path or a symbol. They are conservative on purpose: a candidate
must look like the thing it claims to be, because a wrong advisory fact
is worse than a missing one.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import re
from typing import TYPE_CHECKING, Final, cast

from mahavishnu.plan_execution_index.scope import DEFAULT_KIND

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mahavishnu.plan_index.types import RequirementDict

__all__ = [
    "PlanFacts",
    "Provenance",
    "advisory_paths",
    "advisory_symbols",
    "facts_from_record",
]


class Provenance(StrEnum):
    """Where a fact came from, and therefore what it may be used for.

    VERIFIED -- parsed from the frontmatter, or computed from the tree.
    May drive a hard gate and may create a bundle.
    ADVISORY -- scraped from the plan prose. May only lower confidence
    or raise a "needs evidence" flag.
    """

    VERIFIED = "verified"
    ADVISORY = "advisory"


@dataclass(frozen=True, slots=True)
class PlanFacts:
    """One plan's facts, each of them verified or advisory.

    Every field but ``named_files`` and ``named_symbols`` is **verified**:
    it comes from the plan's own record. Those two are **advisory**: they
    are scraped from the plan's prose, so they may only lower confidence
    or raise a "needs evidence" flag -- never drive a hard gate.

    Every field carries a default, so a caller can build a partial
    record; :func:`facts_from_record` is the constructor that fills one
    in from a real record.

    ``repo`` is the **ecosystem manifest's** name for the repository --
    ``mahavishnu``, ``akosha`` -- not the git remote URL the store
    carries. The manifest name is the corpus's namespace: it is how a
    ``blocks_on`` or ``related_plans`` target spells a sibling repo's
    plan. See :func:`facts_from_record` for why the two differ.
    """

    plan_id: str = ""
    repo: str = ""
    path: str = ""
    title: str = ""
    status: str = ""
    role: str = ""
    kind: str = DEFAULT_KIND
    topic: str = ""
    last_reviewed: str = ""
    updated_at_ms: int = 0
    requirements: tuple[RequirementDict, ...] = ()
    related_plans: tuple[str, ...] = ()
    blocks_on: tuple[str, ...] = ()
    named_files: tuple[str, ...] = ()
    named_symbols: tuple[str, ...] = ()
    store: str = ""


# The file suffixes a repo-relative path may end with.
_PATH_SUFFIXES: Final[tuple[str, ...]] = (
    ".py",
    ".toml",
    ".yaml",
    ".yml",
    ".json",
    ".md",
    ".sh",
    ".ini",
    ".cfg",
    ".txt",
)

# Inline code spans: how plan prose writes a path or a symbol.
_CODE_SPAN_RE: Final[re.Pattern[str]] = re.compile(r"`([^`\n]+)`")

# A dotted name: ``a.b``, ``mahavishnu.core.app.create_app``.
_DOTTED_NAME_RE: Final[re.Pattern[str]] = re.compile(
    r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+"
)


def advisory_paths(body: str) -> tuple[str, ...]:
    """The repo-relative paths the plan's prose names.

    A candidate must be an inline code span that looks like a path
    inside this repository: it carries a directory separator and ends
    with a recognised file suffix. A bare word such as ``README`` is not
    a path, and neither is a URL, an absolute path, or a span that holds
    a whole command.

    The result is sorted and de-duplicated: the same body always yields
    the same tuple.
    """
    found: set[str] = set()
    for span in _CODE_SPAN_RE.findall(body):
        candidate = span.strip()
        if _is_repo_relative_path(candidate):
            found.add(candidate)
    return tuple(sorted(found))


def advisory_symbols(body: str) -> tuple[str, ...]:
    """The dotted names the plan's prose names.

    A symbol is a dotted name -- ``Config.validate`` -- so a bare
    ``create_app`` is not one. A file name is not a symbol either: it is
    dotted, but it names a file.

    The result is sorted and de-duplicated: the same body always yields
    the same tuple.
    """
    found: set[str] = set()
    for span in _CODE_SPAN_RE.findall(body):
        for candidate in _DOTTED_NAME_RE.findall(span):
            if _is_symbol(candidate):
                found.add(candidate)
    return tuple(sorted(found))


def facts_from_record(
    record: Mapping[str, object],
    body: str,
    *,
    repo: str | None = None,
) -> PlanFacts:
    """Build one plan's facts from its store record and its body.

    ``record`` is the shape the plan index store hands out (a
    ``PlanRecordDict``). It is read leniently, so a missing key is never
    an error: an absent requirement list is no requirements, an absent
    timestamp is ``0``, an absent ``kind`` is a plan.

    The advisory fields are scraped from ``body`` and are never read from
    the record -- they are computed here and never persisted.

    ``repo`` names the repository in the **ecosystem manifest's**
    vocabulary, and overrides the record's own ``repo`` field. The two
    are not the same string, and the difference matters:

    - The record's ``repo`` is a git remote URL. It is an *identity
      input* -- the plan id is derived from it -- so it cannot be
      changed to a friendlier name without minting new ids for every
      plan in the fleet.
    - The corpus names a plan by ``<manifest-repo-name>/<path>``, because
      that is how a ``blocks_on`` or ``related_plans`` target spells a
      sibling repo's plan: ``akosha/docs/plans/2026-11-17-....md``.

    So the manifest name is what :attr:`PlanFacts.repo` must carry. A
    caller that has the manifest in hand passes it; a caller that does
    not gets the record's URL, which is honest but is not the corpus's
    namespace -- and a corpus keyed one way while a resolver is given
    the other makes every target MISSING.
    """
    return PlanFacts(
        plan_id=_as_str(record.get("plan_id")),
        repo=repo if repo is not None else _as_str(record.get("repo")),
        path=_as_str(record.get("path")),
        title=_as_str(record.get("title")),
        status=_as_str(record.get("status")),
        role=_as_str(record.get("role")),
        kind=_as_str(record.get("kind")) or DEFAULT_KIND,
        topic=_as_str(record.get("topic")),
        last_reviewed=_as_str(record.get("last_reviewed")),
        updated_at_ms=_as_int(record.get("updated_at_ms")),
        requirements=_as_requirements(record.get("requirements")),
        related_plans=_as_str_tuple(record.get("related_plans")),
        blocks_on=_as_str_tuple(record.get("blocks_on")),
        named_files=advisory_paths(body),
        named_symbols=advisory_symbols(body),
        store=_store_of(_as_str(record.get("path"))),
    )


#: The stores the corpus is drawn from, and the directory each lives in.
#: The path decides the store, because the path is what the corpus
#: walked: a document under ``docs/feature-tracking/`` is a feature
#: record however it is typed.
_STORE_DIRECTORIES: Final[tuple[tuple[str, str], ...]] = (
    ("docs/feature-tracking/", "feature-tracking"),
    ("docs/plans/", "plans"),
    ("docs/specs/", "specs"),
)


def _store_of(path: str) -> str:
    """The store a document's path names, or ``""`` when it names none.

    The feature-tracking store is singled out because its status axis is
    the feature lifecycle, not the plan lifecycle; the scope table maps
    one onto the other, and the requirement rule reads the mapped value.
    """
    for prefix, store in _STORE_DIRECTORIES:
        if path.startswith(prefix):
            return store
    return ""


def _is_repo_relative_path(text: str) -> bool:
    """Whether the text names a file inside the repository."""
    if "/" not in text:
        return False
    if "://" in text:
        # A URL, not a path inside the repository.
        return False
    if text.startswith(("/", "~")):
        # Absolute, or outside the repository.
        return False
    if any(character.isspace() for character in text):
        # A path is one token; a span with spaces is a command or a phrase.
        return False
    return text.endswith(_PATH_SUFFIXES)


def _is_symbol(text: str) -> bool:
    """Whether the text names a dotted symbol rather than a file."""
    if not _DOTTED_NAME_RE.fullmatch(text):
        return False
    # A file name is dotted too; it names a file, not a symbol.
    return not text.endswith(_PATH_SUFFIXES)


def _as_str(value: object, default: str = "") -> str:
    """The value when it is a string, otherwise the default."""
    return value if isinstance(value, str) else default


def _as_int(value: object, default: int = 0) -> int:
    """The value when it is an integer, otherwise the default."""
    return value if isinstance(value, int) else default


def _as_str_tuple(value: object) -> tuple[str, ...]:
    """The value's strings when it is a list, otherwise nothing."""
    if not isinstance(value, list):
        return ()
    return tuple(item for item in value if isinstance(item, str))


def _as_requirements(value: object) -> tuple[RequirementDict, ...]:
    """The value's requirement mappings when it is a list, otherwise none."""
    if not isinstance(value, list):
        return ()
    return tuple(
        cast("RequirementDict", item) for item in value if isinstance(item, dict)
    )
