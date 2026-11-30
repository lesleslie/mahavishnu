"""Recommend the execution surface that should own a plan's work.

The advisory index answers one question about a plan: *which* surface
should carry the work -- a pool, a durable workflow engine, a skill, an
agent, or a single MCP tool. The answer is resolved from the **live**
registries, read at call time. A committed snapshot would be a second
source of truth for the fleet's pools, skills and tools, which is
exactly the failure this module exists to prevent.

Where each category comes from
-------------------------------

``pools``
    ``mahavishnu.pools._registry.list_pool_types()`` -- the pool types
    that registered themselves.
``tools``
    the keys of ``mahavishnu.mcp.tool_versions.TOOL_VERSIONS``.
``skills``
    a skills-directory scan -- see the note below.
``engines``
    empty. See the note below.
``agents``
    empty. See the note below.

Note (D9) -- the skill catalog comes from the skills directory, not
from ``SkillRegistry``
--------------------------------------------------------------------------

``SkillRegistry`` (``mahavishnu/core/skill_registry.py``) is an
in-memory *promotion* registry: it holds the versions a skill has been
promoted to, in ``self._versions``. There is no module-level
singleton, and a freshly constructed registry holds nothing, so
``SkillRegistry().list_active()`` returns ``[]`` every time. The only
instantiation in the codebase is ``app.skill_registry =
SkillRegistry()`` in ``mahavishnu/core/bootstrap.py``, and that
registry is empty too unless something promoted a skill through it.

So the skill catalog is read from the **skills directories** instead:
``<repository root>/.claude/skills/*/SKILL.md``. A directory counts as
a skill when it holds a ``SKILL.md``, and the directory's name is the
skill's name. That is the same source ``mahavishnu list-skills`` and
the TUI's skill browser read, so the catalog names skills an operator
can actually run.

**Only the repository's own skills are read.** The operator's global
skills (``~/.claude/skills``) are deliberately excluded: they are not
part of this repository, so a tracked document that names them
depends on the machine it was generated on. The same reasoning applies
to the repository root itself -- it is resolved by walking up to the
``.git`` entry, not by counting directories up from this file, which
would be ``site-packages`` for an installed package.


Note (D10) -- three of the five enum members are not producible
-----------------------------------------------------------------

``ExecutionSurface.ENGINE``, ``ExecutionSurface.AGENT`` and
``ExecutionSurface.MCP_TOOL`` are never produced from the live
catalog:

* ``ENGINE`` -- the adapter registry's only accessor,
  ``MCPAdapterRegistryClient.list_adapters()``
  (``mahavishnu/core/oneiric_client.py``), is ``async``, and this
  module is synchronous. No synchronous accessor is pinned, so
  ``catalog.engines`` is empty and an umbrella plan lands in the "no
  live engine is registered" branch -- ``POOL``, ``detail=""``,
  ``confident=False``. That is the honest outcome, not a defect to
  paper over. :func:`recommend_surface` still selects ``ENGINE``
  when a caller hands it a catalog that has engines.
* ``AGENT`` -- the agent registry has no pinned public accessor, so
  ``catalog.agents`` is empty and no branch selects it.
* ``MCP_TOOL`` -- no branch of the decision table selects a tool. The
  catalog carries tools so a caller can match one itself.

Only ``POOL`` and ``SKILL`` are producible from the live catalog.

Note (D11) -- a recommendation that names no entry says so
------------------------------------------------------------

A topic that names no entry in the chosen category yields an empty
``detail`` and ``confident=False``. There is no fallback to "the
first entry": the catalog is sorted, so the first entry is always the
same entry, and publishing it as the answer named a pool that
``settings/mahavishnu.yaml`` disables -- at full confidence, as a
rule.

When a registry read fails
--------------------------

Each category is read independently. A read that raises leaves **that
category empty** and the catalog still builds: an unreadable pool
registry must not take the index down. The failure is logged with
``logger.exception``, not raised.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Final

from mahavishnu.plan_execution_index.bundles import implementation_repos

if TYPE_CHECKING:
    from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "ExecutionSurface",
    "SurfaceCatalog",
    "SurfaceRecommendation",
    "build_surface_catalog",
    "recommend_surface",
]

logger = logging.getLogger(__name__)

# The role that marks a plan as an umbrella: it aggregates child plans.
_UMBRELLA_ROLE: Final[str] = "umbrella"

# The shortest the shorter of (topic, entry) may be for a substring
# match to count. Below this a two-letter pool type ("pi") matches
# inside an unrelated topic ("public-api").
_MIN_SUBSTRING_LENGTH: Final[int] = 4

# Why a substring match must land on a token boundary
# --------------------------------------------------
#
# A substring that begins in the middle of a word is a coincidence,
# not a name. "eval" is a live pool type, and the topic
# "fleet-memory-retrieval" contains the letters "eval" -- inside
# "trieval" -- so a plain substring rule published that plan against
# the eval pool, which ``settings/mahavishnu.yaml`` disables.
#
# So a substring match must START at a token boundary: at the first
# character of the other string, or immediately after a character that
# is neither a letter nor a digit. "jot-read" still matches inside
# "jot-read-notes" (the hyphen is a boundary) and "session-buddy"
# still matches inside "api-session-buddy-work"; "eval" no longer
# matches inside "retrieval", because the "r" before it is a letter.


# The file that makes a directory a skill.
_SKILL_FILE: Final[str] = "SKILL.md"


class ExecutionSurface(StrEnum):
    """The surface that should own a plan's work.

    Only ``POOL`` and ``SKILL`` are producible from the live catalog;
    see the module docstring for why the other three are not.
    """

    POOL = "pool"
    ENGINE = "engine"
    SKILL = "skill"
    AGENT = "agent"
    MCP_TOOL = "mcp_tool"


@dataclass(frozen=True, slots=True)
class SurfaceCatalog:
    """The live entries a recommendation may name.

    Every field is a tuple of names, read from a live registry at the
    moment the catalog was built. An empty tuple means "nothing is
    registered here", which is not the same as "nothing was read" --
    the reader records that difference in the log.
    """

    pools: tuple[str, ...]
    engines: tuple[str, ...]
    skills: tuple[str, ...]
    agents: tuple[str, ...]
    tools: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SurfaceRecommendation:
    """Which surface should own a plan's work, and why.

    ``detail`` names a concrete entry in the chosen category, or is
    ``""`` when no entry can be named -- either because the category is
    empty, or because the plan's topic names none of its entries.
    ``confident`` is ``False`` in both of those cases: the plan still
    needs somewhere to go, and the index says it does not know where.

    ``surface`` is the rule's verdict, and it is reported even when the
    rule could not name an entry. The rule that fired is still true;
    only the entry is missing.
    """

    surface: ExecutionSurface
    detail: str
    reason: str
    confident: bool


def build_surface_catalog(project_root: Path | None = None) -> SurfaceCatalog:
    """Read the live registries and return the catalog of surfaces.

    Every category is read from its own registry at call time: never a
    hard-coded list, never a committed snapshot. A registry that
    cannot be read leaves its category empty and the catalog still
    builds; the failure is logged, not raised.

    ``project_root`` is the repository whose skills the catalog may
    name. A caller that knows the root -- the generator knows the
    corpus root -- passes it, so the catalog does not have to guess
    where the repository is. When it is omitted the root is resolved
    from this module's own location; see :func:`_project_root`.
    """
    return SurfaceCatalog(
        pools=_read_pools(),
        engines=(),
        skills=_read_skills(project_root),
        agents=(),
        tools=_read_tools(),
    )


def recommend_surface(
    facts: PlanFacts,
    catalog: SurfaceCatalog,
) -> SurfaceRecommendation:
    """Pick the surface that should own this plan's work.

    The surface is chosen from the catalog, and the ``detail`` names a
    concrete entry in it. When nothing matches, the recommendation is
    POOL with ``confident=False`` -- the plan still needs somewhere to
    go, but the index does not know where, and says so.

    The decision table, one branch per row:

    ==========================  =======  ==========================
    Condition                   Surface  Reason
    ==========================  =======  ==========================
    ``role == "umbrella"``      ENGINE   aggregates child plans
    no ``requirements:``        SKILL    analysis or decomposition
    requirements span 2+ repos  POOL     cross-repo execution
    otherwise                   POOL     single-repo implementation
    ==========================  =======  ==========================

    The "2+ repos" row counts the repositories the plan's
    requirements name, split on commas -- a requirement may name
    several.

    When the chosen category is empty in the catalog, the
    recommendation is POOL with an empty ``detail``, ``confident``
    false, and the reason "no live <category> is registered". When
    the category is populated but the plan's topic names none of its
    entries, the recommendation keeps the surface the rule chose and
    the reason the rule gave, with an empty ``detail``, ``confident``
    false, and the reason extended by ", but no live <category> entry
    matches this plan's topic". A topic that names nothing never falls
    back to an arbitrary entry.
    """
    if facts.role == _UMBRELLA_ROLE:
        return _recommend(
            catalog.engines,
            ExecutionSurface.ENGINE,
            facts.topic,
            "aggregates child plans — a durable workflow",
            "engine",
        )

    if not facts.requirements:
        return _recommend(
            catalog.skills,
            ExecutionSurface.SKILL,
            facts.topic,
            "no declared requirements — analysis or decomposition",
            "skill",
        )

    repos = implementation_repos(facts)
    if len(repos) >= 2:
        return _recommend(
            catalog.pools,
            ExecutionSurface.POOL,
            facts.topic,
            f"requirements span {len(repos)} repositories — cross-repo execution",
            "pool",
        )

    return _recommend(
        catalog.pools,
        ExecutionSurface.POOL,
        facts.topic,
        "single-repo implementation",
        "pool",
    )


def _recommend(
    entries: tuple[str, ...],
    surface: ExecutionSurface,
    topic: str,
    reason: str,
    category: str,
) -> SurfaceRecommendation:
    """Build the recommendation for one branch of the decision table.

    Two ways the chosen category cannot serve the plan, and they are
    reported differently because they mean different things:

    - the category is EMPTY -- nothing is registered there. The
      recommendation falls back to POOL with no detail and says the
      category is not registered.
    - the category is POPULATED but the plan's topic names none of its
      entries. The rule's verdict and its justification both survive --
      they are still true -- and what is missing is named: no entry,
      and not confident.

    Neither branch falls back to an arbitrary entry. The old code took
    the first entry of the category, and the first entry is always the
    same one -- ``_registry.list_pool_types()`` sorts, so it is always
    "eval" -- which the index then published at full confidence, naming
    a pool that ``settings/mahavishnu.yaml`` disables.
    """
    if not entries:
        return SurfaceRecommendation(
            surface=ExecutionSurface.POOL,
            detail="",
            reason=f"no live {category} is registered",
            confident=False,
        )

    matched = _match_entry(entries, topic)
    if matched is None:
        return SurfaceRecommendation(
            surface=surface,
            detail="",
            reason=(
                f"{reason}, but no live {category} entry matches this plan's topic"
            ),
            confident=False,
        )

    return SurfaceRecommendation(
        surface=surface,
        detail=matched,
        reason=reason,
        confident=True,
    )


def _match_entry(entries: tuple[str, ...], topic: str) -> str | None:
    """The catalog entry the topic names, or None when it names none.

    Exact match first, then a case-insensitive exact match, then a
    case-insensitive substring match in either direction. The
    substring pass requires the shorter of the two to be at least
    ``_MIN_SUBSTRING_LENGTH`` characters AND the match to start at a
    token boundary -- see the note above ``_MIN_SUBSTRING_LENGTH``.

    A topic that names nothing returns None. The caller does not
    substitute an arbitrary entry: a recommendation that names an
    entry the topic does not name is a guess, and the index says it
    does not know rather than publishing the guess.
    """
    if not topic:
        return None

    for entry in entries:
        if entry == topic:
            return entry

    folded = topic.casefold()
    for entry in entries:
        if entry.casefold() == folded:
            return entry

    for entry in entries:
        candidate = entry.casefold()
        if min(len(folded), len(candidate)) < _MIN_SUBSTRING_LENGTH:
            continue
        if _matches_at_boundary(candidate, folded) or _matches_at_boundary(
            folded, candidate
        ):
            return entry

    return None


def _matches_at_boundary(haystack: str, needle: str) -> bool:
    """Whether *needle* appears in *haystack* starting at a token boundary.

    A match that begins inside a word is a coincidence, not a name: the
    letters "eval" are inside "trieval", but "fleet-memory-retrieval"
    is not about the eval pool. The match must start at the first
    character of the haystack, or immediately after a character that is
    neither a letter nor a digit.

    Every occurrence is considered, so a later boundary-aligned match
    still counts when an earlier one does not.
    """
    start = haystack.find(needle)
    while start >= 0:
        if start == 0 or not haystack[start - 1].isalnum():
            return True
        start = haystack.find(needle, start + 1)
    return False


def _read_pools() -> tuple[str, ...]:
    """The live pool types, or nothing when the registry cannot be read."""
    try:
        from mahavishnu.pools._registry import list_pool_types

        return tuple(sorted(set(list_pool_types())))
    except Exception:
        logger.exception("could not read the pool type registry")
        return ()


def _read_tools() -> tuple[str, ...]:
    """The live MCP tool names, or nothing when the registry cannot be read."""
    try:
        from mahavishnu.mcp.tool_versions import TOOL_VERSIONS

        return tuple(sorted(TOOL_VERSIONS))
    except Exception:
        logger.exception("could not read the MCP tool version registry")
        return ()


def _read_skills(project_root: Path | None = None) -> tuple[str, ...]:
    """The live skill names, read from the skills directories.

    The directories are scanned, not the in-memory promotion registry:
    see the module docstring for why.
    """
    names: set[str] = set()
    for root in _skill_roots(project_root):
        try:
            names.update(_skill_names_in(root))
        except OSError:
            logger.exception("could not read the skills directory %s", root)
    return tuple(sorted(names))


def _skill_roots(project_root: Path | None = None) -> tuple[Path, ...]:
    """The directories that hold this repository's skills.

    Only the repository's own skills. The operator's global skills
    (``~/.claude/skills``) are deliberately not read: they belong to
    the machine, not to the repository, so a tracked document that
    names them would differ per machine -- and a document that differs
    per machine is not a document.
    """
    root = project_root if project_root is not None else _project_root()
    if root is None:
        return ()
    return (root / ".claude" / "skills",)


def _skill_names_in(root: Path) -> tuple[str, ...]:
    """The names of the skills in one directory.

    A directory is a skill when it holds a ``SKILL.md``; its name is
    the skill's name, which is what ``mahavishnu list-skills`` prints.
    A directory that holds no ``SKILL.md`` is not a skill, and a
    directory that does not exist holds none.
    """
    if not root.is_dir():
        return ()
    names: list[str] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        if (entry / _SKILL_FILE).is_file():
            names.append(entry.name)
    return tuple(names)


def _project_root() -> Path | None:
    """The repository root that owns this module, when it can be found.

    ``resolve_project_root`` walks up from this module's own location
    looking for a ``.git`` entry, and honours
    ``MAHAVISHNU_PROJECT_ROOT`` first. The previous fallback -- "two
    directories above this file" -- is ``site-packages`` for an
    installed package, so on a machine with the package installed the
    catalogue was resolved from the wrong place entirely, and the
    rendered document differed from the one a checkout produced.

    The import is local so that importing this module does not pull in
    the plan-index package for a caller that only wants the rules.
    """
    from mahavishnu.plan_index.cron_core import resolve_project_root

    return resolve_project_root(Path(__file__).resolve().parent)
