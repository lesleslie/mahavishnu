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
``~/.claude/skills/*/SKILL.md`` (the operator's global skills) and
``<project root>/.claude/skills/*/SKILL.md`` (the repository's own
skills). A directory counts as a skill when it holds a ``SKILL.md``,
and the directory's name is the skill's name. That is the same source
``mahavishnu list-skills`` and the TUI's skill browser read, so the
catalog names skills an operator can actually run.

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
import os
from pathlib import Path
from typing import TYPE_CHECKING, Final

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
    ``""`` when the category is empty. ``confident`` is ``False`` only
    in that case: the plan still needs somewhere to go, and the index
    says it does not know where.
    """

    surface: ExecutionSurface
    detail: str
    reason: str
    confident: bool


def build_surface_catalog() -> SurfaceCatalog:
    """Read the live registries and return the catalog of surfaces.

    Every category is read from its own registry at call time: never a
    hard-coded list, never a committed snapshot. A registry that
    cannot be read leaves its category empty and the catalog still
    builds; the failure is logged, not raised.
    """
    return SurfaceCatalog(
        pools=_read_pools(),
        engines=(),
        skills=_read_skills(),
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

    When the chosen category is empty in the catalog, the
    recommendation is POOL with an empty ``detail``, ``confident``
    false, and the reason "no live <category> is registered".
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
            "no implementation requirements declared — analysis or decomposition",
            "skill",
        )

    repos = _implementation_repos(facts)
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

    An empty category cannot name an entry, so the recommendation
    falls back to POOL with no detail and says the category is not
    registered. Otherwise the detail is the entry the topic names, or
    the first entry when the topic names none.
    """
    if not entries:
        return SurfaceRecommendation(
            surface=ExecutionSurface.POOL,
            detail="",
            reason=f"no live {category} is registered",
            confident=False,
        )

    detail = _match_entry(entries, topic) or entries[0]
    return SurfaceRecommendation(
        surface=surface,
        detail=detail,
        reason=reason,
        confident=True,
    )


def _match_entry(entries: tuple[str, ...], topic: str) -> str | None:
    """The catalog entry the topic names, or None when it names none.

    Exact match first, then a case-insensitive exact match, then a
    case-insensitive substring match in either direction. The
    substring pass requires the shorter of the two to be at least
    ``_MIN_SUBSTRING_LENGTH`` characters, so a short entry does not
    match inside an unrelated topic. A topic that matches nothing
    returns None, and the caller falls back to the first entry.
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
        if folded in candidate or candidate in folded:
            return entry

    return None


def _implementation_repos(facts: PlanFacts) -> tuple[str, ...]:
    """The distinct repositories the plan's requirements name.

    A requirement without a usable ``implementation_repo`` names no
    repository, so it is not counted.
    """
    repos: set[str] = set()
    for requirement in facts.requirements:
        repo = requirement.get("implementation_repo")
        if isinstance(repo, str) and repo.strip():
            repos.add(repo.strip())
    return tuple(sorted(repos))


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


def _read_skills() -> tuple[str, ...]:
    """The live skill names, read from the skills directories.

    The directories are scanned, not the in-memory promotion registry:
    see the module docstring for why.
    """
    names: set[str] = set()
    for root in _skill_roots():
        try:
            names.update(_skill_names_in(root))
        except OSError:
            logger.exception("could not read the skills directory %s", root)
    return tuple(sorted(names))


def _skill_roots() -> tuple[Path, ...]:
    """The directories that hold skills on this machine.

    The repository's own skills come first, then the operator's global
    ones. A name that appears in both is counted once.
    """
    roots: list[Path] = []
    project_root = _project_root()
    if project_root is not None:
        roots.append(project_root / ".claude" / "skills")
    home = _home()
    if home is not None:
        roots.append(home / ".claude" / "skills")
    return tuple(roots)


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

    ``MAHAVISHNU_PROJECT_ROOT`` overrides it, which is the convention
    the rest of the codebase uses for the same question.
    """
    override = os.environ.get("MAHAVISHNU_PROJECT_ROOT")
    if override:
        return Path(override).expanduser()
    # <repo>/mahavishnu/plan_execution_index/surfaces.py -> <repo>
    return Path(__file__).resolve().parents[2]


def _home() -> Path | None:
    """The operator's home directory, when it can be found."""
    try:
        return Path.home()
    except RuntimeError:
        # No home directory to expand "~" against.
        return None
