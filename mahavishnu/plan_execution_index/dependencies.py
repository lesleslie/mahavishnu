"""What each plan is waiting on, and the graph that says so.

A plan's ``blocks_on:`` frontmatter names the work it waits on. The names
are paths -- the frontmatter's own spelling of a target -- and this module
is where a path becomes an identity.

**The graph is id-space.** Every key and every value of the dependency
graph is a plan id, never a path. The ranker's whole contract is id-space
(``task["id"]``, ``task["depends_on"]``), so a graph of paths would strand
every dependent in the ranker's circular-dependency fallback: the
topological sort decrements a dependent's in-degree only for blockers it
can see, and a path is never a task id. The conversion happens exactly
once, in :func:`resolve_blocker`, and never again.

**The corpus covers everything the index read.** A shipped plan is out of
scope for the ranking, but it is still in the corpus: "not ranked" is not
"not there". Reporting a shipped blocker as MISSING -- "superseded" --
would tell a reader the plan was thrown away when it was merely finished,
and would un-block its dependents for the wrong reason.

**The graph is closed over the ranked set.** An edge is created only when
the blocker is itself a ranked plan. A blocker outside the ranked set is
still reported -- its resolution carries it -- so the index can say what a
plan is waiting on, but it does not become an edge: the ranker cannot see
it, and an edge it cannot decrement never releases the dependent.

**The repo string is the manifest name, on both sides.** The corpus key
and the ``repo`` argument must be the same string: the ecosystem
manifest's repo name. The store's own ``record["repo"]`` is a git remote
URL, so a caller that keys the corpus with the manifest name must also
pass the manifest name here. Mixing the two -- a corpus keyed by
``mahavishnu`` and a ``repo`` of a git remote URL -- makes every target
MISSING, which reads as "superseded" rather than as the wiring mistake it
is.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from mahavishnu.plan_execution_index.scope import normalize_status

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mahavishnu.plan_execution_index.facts import PlanFacts
    from mahavishnu.plan_index.types import PlanRecordDict

__all__ = [
    "BlockerResolution",
    "BlockerState",
    "BlockerTarget",
    "blocking_plans",
    "build_dependency_graph",
    "corpus_from_records",
    "resolve_blocker",
]


class BlockerState(StrEnum):
    """What the corpus knows about one ``blocks_on`` target.

    RESOLVED -- the target exists and has shipped. Satisfied; it blocks
        nothing.
    PENDING -- the target exists and has not shipped. Still waiting, so it
        blocks. A target whose status could not be resolved is PENDING too:
        we cannot prove it shipped, so it blocks.
    MISSING -- the target does not exist. Superseded, archived or never
        indexed; it blocks nothing.
    BROKEN -- the target is unreadable or malformed. Escalate.
    EXTERNAL -- ``ext:<id>``, or a path that is not a plan document.
        Normal; it blocks nothing.
    """

    RESOLVED = "resolved"
    PENDING = "pending"
    MISSING = "missing"
    BROKEN = "broken"
    EXTERNAL = "external"


@dataclass(frozen=True, slots=True)
class BlockerTarget:
    """What the corpus knows about one ``blocks_on`` target path.

    ``status`` is the target's lifecycle status, or ``None`` when it could
    not be resolved -- an unfilled template placeholder, or a status
    outside every known vocabulary. ``plan_id`` is the target's repo-scoped
    plan id, or ``None`` when the document is not a plan at all.
    """

    status: str | None
    plan_id: str | None


@dataclass(frozen=True, slots=True)
class BlockerResolution:
    """The verdict on one ``blocks_on`` target.

    ``plan_id`` is the resolved target's plan id -- the one place a path
    becomes an id -- so no consumer ever compares a path to an id. It is
    ``None`` when the target did not resolve to a plan.
    """

    target: str
    state: BlockerState
    detail: str
    plan_id: str | None = None


# The prefix that names a target outside the corpus entirely.
_EXTERNAL_PREFIX: Final[str] = "ext:"

# The statuses that mean the target has shipped and blocks nothing.
_SHIPPED_STATUSES: Final[frozenset[str]] = frozenset({"shipped", "complete"})


def corpus_from_records(
    records_by_repo: Mapping[str, Sequence[PlanRecordDict]],
) -> dict[str, BlockerTarget]:
    """Key every plan and spec document the index read by ``<repo>/<path>``.

    ``records_by_repo`` maps a repo NAME -- the ecosystem manifest's name,
    the same string ``PlanFacts.repo`` carries -- to the records read from
    that repo.

    The map covers EVERY document read, in scope or not. A shipped plan is
    excluded from the ranked set but is still in the corpus, so a blocker
    that has shipped resolves RESOLVED rather than MISSING: "not ranked"
    is not "not there", and reporting it MISSING would tell a reader that
    a plan was superseded when it was merely finished.

    A record whose status cannot be resolved into the lifecycle
    vocabulary is carried with ``status=None``: the document exists, but
    nothing can prove it shipped, so it blocks.
    """
    corpus: dict[str, BlockerTarget] = {}
    for repo, records in records_by_repo.items():
        for record in records:
            path = _as_optional_str(record.get("path"))
            if not path:
                continue
            raw_status = record.get("status")
            status = (
                normalize_status(raw_status) if isinstance(raw_status, str) else None
            )
            corpus[f"{repo}/{path}"] = BlockerTarget(
                status=status,
                plan_id=_as_optional_str(record.get("plan_id")),
            )
    return corpus


def resolve_blocker(
    target: str,
    *,
    repo: str,
    corpus: Mapping[str, BlockerTarget],
) -> BlockerResolution:
    """Resolve one ``blocks_on`` entry.

    ``corpus`` is keyed by ``<repo>/<path>`` and covers every plan and
    spec document the index read -- in scope or not, this repo or a
    sibling. ``repo`` is the referring plan's own repo.

    A bare target is repo-relative (the schema's convention) and resolves
    inside the referring plan's repo; a target whose first segment names
    another repo resolves there. The lookup is local first, then qualified,
    so no ambiguity error is needed.

    This is the ONE place a target path becomes a plan id. The result
    carries the id, so no consumer ever compares a path to an id.
    """
    if not target.strip():
        return BlockerResolution(target, BlockerState.BROKEN, "empty target")
    if target.startswith(_EXTERNAL_PREFIX):
        return BlockerResolution(target, BlockerState.EXTERNAL, "external identifier")
    if target.startswith("/") or _has_whitespace(target):
        return BlockerResolution(
            target,
            BlockerState.BROKEN,
            "target is not a repo-relative path",
        )

    entry = corpus.get(f"{repo}/{target}")
    if entry is None:
        # The target may already be qualified as "<repo>/<path>".
        entry = corpus.get(target)
    if entry is None:
        return BlockerResolution(
            target,
            BlockerState.MISSING,
            "target is not in the corpus — absent, archived, or not indexed",
        )

    if entry.plan_id is None:
        return BlockerResolution(
            target,
            BlockerState.EXTERNAL,
            "target is not a plan document",
        )

    if entry.status is None:
        return BlockerResolution(
            target,
            BlockerState.PENDING,
            "target status could not be resolved: assuming pending, so it blocks",
            entry.plan_id,
        )

    if entry.status in _SHIPPED_STATUSES:
        return BlockerResolution(
            target,
            BlockerState.RESOLVED,
            f"target status is {entry.status!r}: shipped, so it does not block",
            entry.plan_id,
        )

    return BlockerResolution(
        target,
        BlockerState.PENDING,
        f"target status is {entry.status!r}: not shipped, so it blocks",
        entry.plan_id,
    )


def build_dependency_graph(
    facts: list[PlanFacts],
    resolutions: Mapping[str, list[BlockerResolution]],
) -> dict[str, list[str]]:
    """Map each plan_id to the plan_ids it is blocked by.

    Keys and values are BOTH plan ids -- never paths. A path is the
    frontmatter's spelling of a target; an id is the identity the graph,
    the bundler and the ranker share. The path-to-id conversion happens
    once, in :func:`resolve_blocker`.

    Only PENDING blockers become edges, and only when the blocker's id is
    itself a ranked plan: the ranker's topological sort decrements a
    dependent's in-degree only for blockers it can see, so an edge to a
    plan outside the ranked set would strand the dependent in the ranker's
    circular-dependency fallback instead of releasing it after its
    blocker. The graph is therefore closed over the ranked set:
    ``set(values)`` is a subset of ``set(keys)``.

    A blocker outside the ranked set is still reported -- its resolution
    carries it -- so the index can say what a plan is waiting on.
    """
    ranked = {fact.plan_id for fact in facts}
    graph: dict[str, list[str]] = {}
    for fact in facts:
        blockers: list[str] = []
        for resolution in resolutions.get(fact.plan_id, []):
            if resolution.state is not BlockerState.PENDING:
                continue
            blocker_id = resolution.plan_id
            if blocker_id is None or blocker_id not in ranked:
                continue
            if blocker_id not in blockers:
                blockers.append(blocker_id)
        graph[fact.plan_id] = blockers
    return graph


def blocking_plans(graph: Mapping[str, list[str]]) -> dict[str, list[str]]:
    """Invert the graph: plan_id -> plan_ids it blocks."""
    inverse: dict[str, list[str]] = {}
    for plan_id, blockers in graph.items():
        for blocker in blockers:
            inverse.setdefault(blocker, []).append(plan_id)
    return inverse


def _has_whitespace(text: str) -> bool:
    """Whether the text holds whitespace -- a path is one token."""
    return any(character.isspace() for character in text)


def _as_optional_str(value: object) -> str | None:
    """The value when it is a non-empty string, otherwise None."""
    if isinstance(value, str):
        return value or None
    return None
