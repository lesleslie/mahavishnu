"""State what kind of work a plan is, and what the reader must supply.

The advisory index answers one question about a plan: *what kind of work
is this, and what does someone need in order to do it?* The answer comes
from the plan's own facts -- its store, its role, its declared
requirements, the repositories those requirements name -- and from
nothing else.

Note (D12) -- the index states a requirement; it does not name an entry
--------------------------------------------------------------------------
Until 2026-11-30 this module answered a different question: which *live*
registry entry should carry the work -- a pool type, a skill name, an MCP
tool. It read those registries at call time and matched the plan's
``topic`` against them by substring.

That never worked, and it could not have. The plan corpus carries 231
distinct ``topic:`` values -- ``convergence-control-plane``,
``routing-composition``, ``observability``, ``mcp-design`` -- while the
catalogues hold 43 skill names, 6 pool types and 180 MCP tool names.
The two vocabularies are orthogonal: a workstream slug is not a surface
name, and no amount of tuning makes one into the other. The index
answered 33 rows with "no live pool entry matches this plan's topic",
capped every row's confidence at 0.500, and told the reader it did not
know where the work should go.

Deriving the entry from the plan's *body* was measured and rejected
too: ``pi`` appears in 94 of 94 documents, ``mahavishnu`` in 90, ``jot``
in 15. The repository's own name swamps the signal.

So the index now states the **shape** of the work and the **capability**
the reader must supply, and leaves the choice of entry to whoever acts on
the recommendation. That is the honest division of labour: the index
knows what the plan is; the caller knows what it has.

The consequence is that the live registries leave the render path
entirely. The tracked document is now a pure function of the corpus and
the rules -- no pool registry, no skills directory, no tool registry --
which is the fix `mahavishnu/core/merge_to_main.py` asks for when it
keeps the pool registry and the skills catalogue outside the generator's
protected input set.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
import logging
from typing import TYPE_CHECKING, Final

from mahavishnu.plan_execution_index.bundles import implementation_repos
from mahavishnu.plan_execution_index.scope import normalize_status

if TYPE_CHECKING:
    from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "ExecutionSurface",
    "Requirement",
    "recommend_requirement",
]

logger = logging.getLogger(__name__)

#: The role that marks a plan as an umbrella: it aggregates child plans.
_UMBRELLA_ROLE: Final[str] = "umbrella"

#: The store whose documents carry a feature lifecycle rather than a plan
#: lifecycle. Its vocabulary is mapped onto the plan lifecycle by the
#: scope table, and this module reads the mapped value.
_FEATURE_STORE: Final[str] = "feature-tracking"


class ExecutionSurface(StrEnum):
    """The shape of the work a plan asks for.

    These are kinds of work, not registry entries. A member says what
    kind of thing has to happen; the caller says where it happens.
    """

    CROSS_REPO = "cross-repo orchestration"
    SINGLE_REPO = "single-repo implementation"
    ANALYSIS = "analysis"
    UMBRELLA = "umbrella workflow"
    FEATURE_COMPLETION = "feature completion"


@dataclass(frozen=True, slots=True)
class Requirement:
    """What kind of work this is, and what the reader must supply.

    ``surface`` is the kind of work. ``needs`` names the capability a
    reader has to provide to do it -- the thing the caller cannot guess
    and the index can say.
    """

    surface: ExecutionSurface
    needs: str


# Implements: REQ-EXECIDX-001, REQ-EXECIDX-002
def recommend_requirement(
    facts: PlanFacts,
    *,
    known_repos: frozenset[str] | None = None,
) -> Requirement:
    """Say what kind of work this plan is, and what it needs.

    The decision table, one branch per row. **The feature branch is
    evaluated first**: a feature record carries no ``requirements:`` and
    no ``topic:``, so a top-to-bottom implementation of the table would
    land it on the analysis branch and tell the reader that a partly
    built feature needs analysing.

    ==========================  =======================  ==========================
    Condition                   Surface                  Needs
    ==========================  =======================  ==========================
    from the feature store      feature completion       from the feature table
    ``role == "umbrella"``      umbrella workflow        durable workflow spanning
                                                        the child plans
    no ``requirements:``        analysis                 analysis or decomposition
                                                        before implementation
    requirements span 2+ repos  cross-repo orchestration N-repo coordination +
                                                        pool routing
    otherwise                   single-repo             local worker + repo
                                implementation           checkout
    ==========================  =======================  ==========================

    The "2+ repos" row counts the repositories the plan's requirements
    name, split on commas -- a requirement may name several.

    **A name in that field is not always a repository.** A plan may
    carry a *description* there, deliberately, because naming the real
    repository would publish a name the plan exists to withhold. So the
    count is over the names the **ecosystem manifest** knows: a name the
    manifest carries is a repository that has to coordinate with another,
    and a name it does not carry names nothing that can.

    ``known_repos`` is that set. ``None`` means the fleet's repository
    names are **unknown** -- the manifest could not be read -- and every
    syntactically valid name counts, because a count that under-reports
    coordination is worse than one that over-reports it. A set, however
    small, is authoritative: only those names count.
    """
    if facts.store == _FEATURE_STORE:
        return _feature_requirement(facts)

    if facts.role == _UMBRELLA_ROLE:
        return Requirement(
            surface=ExecutionSurface.UMBRELLA,
            needs="durable workflow spanning the child plans",
        )

    if not facts.requirements:
        return Requirement(
            surface=ExecutionSurface.ANALYSIS,
            needs="analysis or decomposition before implementation",
        )

    repos = implementation_repos(facts)
    if known_repos is not None:
        repos = tuple(repo for repo in repos if repo in known_repos)
    if len(repos) >= 2:
        return Requirement(
            surface=ExecutionSurface.CROSS_REPO,
            needs=f"{len(repos)}-repo coordination + pool routing",
        )

    return Requirement(
        surface=ExecutionSurface.SINGLE_REPO,
        needs="local worker + repo checkout",
    )


# Implements: REQ-EXECIDX-007
def _feature_requirement(facts: PlanFacts) -> Requirement:
    """What a feature record needs, read from its mapped lifecycle value.

    A feature record's status is on the feature-tracking axis, and the
    scope table maps it onto the plan lifecycle. ``built`` maps to
    ``partial`` -- partly delivered, with the rest to do -- and
    ``deferred`` maps to ``draft``.

    The ``deferred`` wording is deliberate. A feature record's
    ``deferred`` means deferred **by choice**, not blocked:
    ``docs/feature-tracking/2026-07-11-ultracode-tier2-parking-lot.md``
    says so in its own text -- *"None -- these are deliberately
    deferred, not blocked"* -- and carries reconsideration triggers
    instead of a dependency. A requirement that said "resolve the named
    dependency" would state something false about it.
    """
    status = normalize_status(facts.status)
    if status == "draft":
        return Requirement(
            surface=ExecutionSurface.FEATURE_COMPLETION,
            needs="reconsider the deferral, then implement",
        )
    return Requirement(
        surface=ExecutionSurface.FEATURE_COMPLETION,
        needs="complete the wiring and reach adoption",
    )
