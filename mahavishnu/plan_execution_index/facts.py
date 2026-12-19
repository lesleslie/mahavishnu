"""Provenance-typed facts about one plan.

Two classes of fact exist in the plan corpus, and the difference decides
what each of them may be used for:

- **verified** -- parsed from the frontmatter, or computed from the tree.
  These are the plan's own declarations, and the store carries them.
- **advisory** -- scraped from the plan prose. A path written in a plan
  body may be aspirational, moved, or deleted, so an advisory fact may
  never drive a hard gate; it may only lower confidence or raise a
  "needs evidence" flag.

Every fact this module carries is **verified**: it comes from the plan's
own record. The advisory class is the vocabulary, not the corpus -- the
prose-scraped facts that once filled it were computed on every build,
read by nothing, and cost a read of every in-scope plan's body to
produce. They are gone; the corpus's facts are its frontmatter.

**One field is not a fact about the document.** ``updated_at_ms`` is the
moment the walk ran, so it arrives here as ``scanned_at_ms`` -- under the
name that says what it is. Nothing may read it as a property of the plan,
and nothing may rank on it: the score is the plan's status class and its
blocker count.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final, cast

from mahavishnu.plan_execution_index.scope import CORPUS_DIR_NAMES, DEFAULT_KIND

if TYPE_CHECKING:
    from collections.abc import Mapping

    from mahavishnu.plan_index.types import RequirementDict

__all__ = [
    "Authorization",
    "PlanFacts",
    "Provenance",
    "effective_authorization",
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


class Authorization(StrEnum):
    """What a plan's verified frontmatter says about starting it.

    This is a separate readiness dimension from dependency confidence.
    ``execution_hold: true`` overrides a declared authorization and yields
    ``HELD``. An absent or unrecognised declaration yields
    ``UNSPECIFIED`` -- never an implicit ``AUTHORIZED``.
    """

    AUTHORIZED = "authorized"
    OPERATOR_REQUIRED = "operator_required"
    HELD = "held"
    UNSPECIFIED = "unspecified"


_AUTHORIZATION_DECLARATIONS: Final[frozenset[str]] = frozenset(
    {
        Authorization.AUTHORIZED.value,
        Authorization.OPERATOR_REQUIRED.value,
        Authorization.HELD.value,
    }
)


def effective_authorization(
    *, execution_hold: bool, authorization: str
) -> Authorization:
    """Resolve the plan's authorization state from verified frontmatter.

    An explicit hold wins over any declared authorization. A declaration
    outside the vocabulary is not a grant, so it reads as unspecified.
    """
    if execution_hold:
        return Authorization.HELD
    if authorization in _AUTHORIZATION_DECLARATIONS:
        return Authorization(authorization)
    return Authorization.UNSPECIFIED


@dataclass(frozen=True, slots=True)
class PlanFacts:
    """One plan's facts, each of them verified or advisory.

    Every field is **verified**: it comes from the plan's own record.

    Every field carries a default, so a caller can build a partial
    record; :func:`facts_from_record` is the constructor that fills one
    in from a real record.

    ``repo`` is the **ecosystem manifest's** name for the repository --
    ``mahavishnu``, ``akosha`` -- not the git remote URL the store
    carries. The manifest name is the corpus's namespace: it is how a
    ``blocks_on`` or ``related_plans`` target spells a sibling repo's
    plan. See :func:`facts_from_record` for why the two differ.

    ``scanned_at_ms`` is the moment the corpus walk ran, not a property
    of the plan. It is named for what it is so that no consumer can
    mistake it for one.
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
    scanned_at_ms: int = 0
    requirements: tuple[RequirementDict, ...] = ()
    related_plans: tuple[str, ...] = ()
    blocks_on: tuple[str, ...] = ()
    store: str = ""
    execution_hold: bool = False
    authorization: str = ""


def facts_from_record(
    record: Mapping[str, object],
    *,
    repo: str | None = None,
) -> PlanFacts:
    """Build one plan's facts from its store record.

    ``record`` is the shape the plan index store hands out (a
    ``PlanRecordDict``). It is read leniently, so a missing key is never
    an error: an absent requirement list is no requirements, an absent
    timestamp is ``0``, an absent ``kind`` is a plan.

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
        scanned_at_ms=_as_int(record.get("updated_at_ms")),
        requirements=_as_requirements(record.get("requirements")),
        related_plans=_as_str_tuple(record.get("related_plans")),
        blocks_on=_as_str_tuple(record.get("blocks_on")),
        store=_store_of(_as_str(record.get("path"))),
        execution_hold=record.get("execution_hold") is True,
        authorization=_as_str(record.get("authorization")),
    )


#: The stores the corpus is drawn from, and the directory each lives in.
#: The path decides the store, because the path is what the corpus
#: walked: a document under ``docs/feature-tracking/`` is a feature
#: record however it is typed.
#:
#: Derived from the scope table's corpus directories, so the corpus is
#: declared once: a store list that can drift from the walk is a store
#: list that lies, and the scope table says exactly that about itself.
_STORE_DIRECTORIES: Final[tuple[tuple[str, str], ...]] = tuple(
    (f"docs/{name}/", name) for name in CORPUS_DIR_NAMES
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
