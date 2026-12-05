"""Groups of plans that should be implemented together.

A bundle is a claim: these plans belong in one piece of work, because
they share something verified. The claim is only as strong as its
evidence, so this module records *why* each bundle exists, and the
provenance of each reason.

**Only verified signals bundle.** Every signal this module uses comes
from the frontmatter, which is the plan's own declaration. The corpus's
facts are its frontmatter and nothing else: a plan's prose is not read
at all, so two plans cannot bundle because they named the same file in
a paragraph. That is the right default -- a path written in a plan body
may be aspirational, moved, or deleted -- and it is also the cheapest:
reading every in-scope plan's body to scrape it produced facts that
nothing read.

The signals, and their confidence contributions:

- a mutual or one-way ``related_plans`` link -- 0.9
- a shared ``blocks_on`` target -- 0.8
- overlapping ``implementation_repo`` across requirements -- 0.7

A bundle's confidence is the **highest** contribution among its reasons,
not their sum: three independent reasons do not make a bundle certain,
they make it well-attested.

**A bundle is identified by what it shares.** The bundle id is a hash
of the shared signals -- the dependency, the repository, the related
plan -- and not of the member set. A bundle's membership may
legitimately change (a third plan waiting on the same dependency
belongs in the same piece of work), and an id built from the members
renamed the bundle when that happened, churning every row that
carried it.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import re
from typing import TYPE_CHECKING, Final, NamedTuple

from mahavishnu.plan_execution_index.facts import Provenance

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from mahavishnu.plan_execution_index.facts import PlanFacts

__all__ = [
    "Bundle",
    "SharedReason",
    "detect_bundles",
    "implementation_repos",
]


#: The human phrase for each signal. One place, so a phrase is never
#: spelled twice in the module.
_SIGNAL_PHRASES: Final[dict[str, str]] = {
    "related_plans": "declared as related plans",
    "shared_blocks_on": "waiting on the same dependency",
    "shared_implementation_repo": "sharing a sibling implementation repo",
}

#: The inverse lookup: the phrase back to the signal that produced it.
_PHRASE_TO_SIGNAL: Final[dict[str, str]] = {
    phrase: signal for signal, phrase in _SIGNAL_PHRASES.items()
}

#: How much each signal contributes to the bundle's confidence.
_CONFIDENCE_BY_SIGNAL: Final[dict[str, float]] = {
    "related_plans": 0.9,
    "shared_blocks_on": 0.8,
    "shared_implementation_repo": 0.7,
}

#: The order signals are reported in, so a bundle reads the same way
#: every time.
_SIGNAL_ORDER: Final[tuple[str, ...]] = (
    "related_plans",
    "shared_blocks_on",
    "shared_implementation_repo",
)

#: A repository slug: lowercase ASCII letters and digits joined by
#: single hyphens -- the fleet's own naming convention
#: (``mahavishnu``, ``mcp-common``, ``session-buddy``).
#:
#: A value that is not a slug is not a repository name. The corpus
#: carries a few such values: ``NotRequired[str]`` copied out of a
#: schema block, and the deliberate placeholder ``private-product``
#: (see ``docs/plans/2026-11-23-private-product-doc-relocation.md``,
#: which says in so many words that it is "not a repository name").
#: Treating one as a repository puts a nonsense key into the bundle
#: reasons -- "sharing a sibling implementation repo: NotRequired[str]"
#: -- and makes the sibling rule compare against nonsense.
#:
#: The rule is SYNTACTIC on purpose. The fleet's roster lives in
#: ``settings/ecosystem.yaml``, which is gitignored, and a roster check
#: would make the tracked index depend on which clones the machine
#: happens to have.
_REPO_SLUG_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


@dataclass(frozen=True, slots=True)
class SharedReason:
    """Why two plans are in the same bundle, and how strong the claim is.

    ``provenance`` is :attr:`Provenance.VERIFIED` for every reason this
    module produces. It is carried rather than implied so that a
    consumer can assert the property -- that no advisory reason ever
    reaches a bundle -- instead of trusting it.
    """

    reason: str
    provenance: Provenance


@dataclass(frozen=True, slots=True)
class Bundle:
    """A group of plans that should be implemented together.

    ``plans`` holds plan ids, never paths. ``bundle_id`` is derived
    from what the members SHARE, not from the members themselves, so
    the id survives a change of membership: a third plan that waits on
    the same dependency joins the bundle and the bundle keeps its id.
    """

    bundle_id: str
    purpose: str
    plans: tuple[str, ...]
    shared_reasons: tuple[SharedReason, ...]
    confidence: float


class _Signal(NamedTuple):
    """One verified signal, with the confidence it carries.

    The confidence travels *with* the signal. It is never recovered by
    mapping a rendered phrase back to a key: that round-trip raises on a
    phrase nobody wrote, and it breaks the moment two signals are given
    the same wording.

    ``shared`` names WHAT the members share -- the dependency they
    both wait on, the repository they both implement into -- and it is
    what the bundle's id is built from. A bundle is identified by the
    thing its members share, not by its members: a bundle's membership
    may legitimately change, and the identity has to survive that.
    """

    signal: str
    phrase: str
    confidence: float
    shared: tuple[str, ...]


def detect_bundles(
    facts: list[PlanFacts],
    graph: Mapping[str, list[str]],
) -> list[Bundle]:
    """Group plans that should be implemented together.

    Only VERIFIED signals create a bundle. Advisory signals (paths and
    symbols scraped from prose) may not: a plan may mention a file it
    merely hopes to touch.

    A bundle is a **set**, not a pair. Three plans waiting on the same
    dependency are one bundle of three, not three bundles of two --
    otherwise the index would report the same shared work three times,
    with three different ids, and a reader could not tell them apart.

    The members of a bundle are connected by signals, transitively: if
    p1 links p2 and p2 links p3, all three belong to one piece of work.
    """
    by_id = {fact.plan_id: fact for fact in facts}
    qualified = {f"{fact.repo}/{fact.path}": fact.plan_id for fact in facts}

    groups = _UnionFind(by_id)

    _union_related_plans(facts, qualified, by_id, groups)
    _union_shared_blocks_on(facts, graph, groups)
    _union_shared_implementation_repo(facts, groups)

    bundles: list[Bundle] = []
    for members in groups.components():
        if len(members) < 2:
            # A plan is not a bundle.
            continue
        signals = _signals_for(members, facts, by_id, qualified, graph)
        if not signals:
            continue
        bundles.append(_build_bundle(members, signals))
    return bundles


def _union_related_plans(
    facts: list[PlanFacts],
    qualified: Mapping[str, str],
    by_id: Mapping[str, PlanFacts],
    groups: _UnionFind,
) -> None:
    """Union the plans that declare each other as related.

    A link is symmetric: A naming B bundles A and B whether or not B
    names A. A target that names a document outside the corpus creates no
    bundle -- there is nobody to bundle with -- and a plan never bundles
    with itself.
    """
    for fact in facts:
        for target in fact.related_plans:
            other = _resolve_related(target, fact.repo, qualified)
            if other is None or other == fact.plan_id:
                continue
            if other not in by_id:
                continue
            groups.union(fact.plan_id, other)


def _union_shared_blocks_on(
    facts: list[PlanFacts],
    graph: Mapping[str, list[str]],
    groups: _UnionFind,
) -> None:
    """Union the plans that wait on the same thing.

    Two spellings of the same signal. The **raw** ``blocks_on`` target
    groups the plans that name it, whether or not the target resolves to
    a ranked plan. The **resolved** blocker groups the plans that wait on
    the same plan id. Both are the same signal at the same confidence.
    """
    by_target: dict[str, list[str]] = {}
    for fact in facts:
        for target in fact.blocks_on:
            by_target.setdefault(target, []).append(fact.plan_id)
    for plan_ids in by_target.values():
        _union_all(plan_ids, groups)

    by_blocker: dict[str, list[str]] = {}
    for plan_id, blockers in graph.items():
        for blocker in blockers:
            by_blocker.setdefault(blocker, []).append(plan_id)
    for plan_ids in by_blocker.values():
        _union_all(plan_ids, groups)


def _union_shared_implementation_repo(
    facts: list[PlanFacts],
    groups: _UnionFind,
) -> None:
    """Union the plans whose requirements name the same repository.

    A requirement without a usable ``implementation_repo`` names no
    repository, so it counts for nothing.

    The shared repository must be a **sibling** of the plans -- not the
    repository the plans themselves live in. Two plans that both
    implement into their own repository are not sharing a sibling; they
    are two plans in the same place, which is not a coordination signal
    at all. On the live corpus the own-repo value is near-universal
    (``mahavishnu`` appears in five plans), so allowing it would merge
    unrelated work into one execution unit on the strength of the
    weakest signal there is.

    The exclusion compares ONE repository name against the plan's own
    repository, so it only works when ``implementation_repo`` names one
    repository at a time. That is why the value is split on commas
    first: a composite such as ``akosha, mahavishnu`` never equals
    ``mahavishnu``, so before the split the plan's own repository rode
    in inside the composite and was published as a "sibling" -- the
    exact false claim the plan's own note D25 was written to close.
    """
    by_repo: dict[str, list[str]] = {}
    for fact in facts:
        for repo in implementation_repos(fact):
            if repo == fact.repo:
                # Not a sibling of this plan -- it is this plan's own
                # repository.
                continue
            by_repo.setdefault(repo, []).append(fact.plan_id)
    for plan_ids in by_repo.values():
        _union_all(plan_ids, groups)


def _union_all(plan_ids: Sequence[str], groups: _UnionFind) -> None:
    """Union every plan in the group with the first one."""
    unique = sorted(set(plan_ids))
    if len(unique) < 2:
        return
    first = unique[0]
    for plan_id in unique[1:]:
        groups.union(first, plan_id)


def _signals_for(
    members: Sequence[str],
    facts: list[PlanFacts],
    by_id: Mapping[str, PlanFacts],
    qualified: Mapping[str, str],
    graph: Mapping[str, list[str]],
) -> list[_Signal]:
    """The verified signals that hold this group together.

    The detail is computed at the **group** level rather than per pair,
    so the same group always reads the same way however the links were
    discovered.
    """
    member_set = set(members)
    signals: list[_Signal] = []

    related: set[str] = set()
    for plan_id in members:
        fact = by_id.get(plan_id)
        if fact is None:
            continue
        for target in fact.related_plans:
            other = _resolve_related(target, fact.repo, qualified)
            if other is not None and other in member_set and other != plan_id:
                related.add(target)
    if related:
        signals.append(
            _Signal(
                "related_plans",
                f"{_describe('related_plans')}: {', '.join(sorted(related))}",
                _CONFIDENCE_BY_SIGNAL["related_plans"],
                tuple(sorted(related)),
            )
        )

    shared_targets: set[str] = set()
    for target, plan_ids in _by_target(facts).items():
        holders = member_set & set(plan_ids)
        if len(holders) >= 2:
            shared_targets.add(target)
    shared_blockers: set[str] = set()
    for blocker, plan_ids in _by_blocker(graph).items():
        holders = member_set & set(plan_ids)
        if len(holders) >= 2:
            shared_blockers.add(blocker)
    if shared_targets or shared_blockers:
        shared = shared_targets | shared_blockers
        signals.append(
            _Signal(
                "shared_blocks_on",
                f"{_describe('shared_blocks_on')}: {', '.join(sorted(shared))}",
                _CONFIDENCE_BY_SIGNAL["shared_blocks_on"],
                tuple(sorted(shared)),
            )
        )

    shared_repos: set[str] = set()
    for repo, plan_ids in _by_implementation_repo(facts).items():
        holders = member_set & set(plan_ids)
        if len(holders) >= 2:
            shared_repos.add(repo)
    if shared_repos:
        signals.append(
            _Signal(
                "shared_implementation_repo",
                (
                    f"{_describe('shared_implementation_repo')}: "
                    f"{', '.join(sorted(shared_repos))}"
                ),
                _CONFIDENCE_BY_SIGNAL["shared_implementation_repo"],
                tuple(sorted(shared_repos)),
            )
        )

    return signals


def _build_bundle(members: Sequence[str], signals: list[_Signal]) -> Bundle:
    """Assemble one bundle from its members and the signals behind it."""
    plans = tuple(sorted(members))
    unique = _dedupe_signals(signals)
    reasons = tuple(
        SharedReason(reason=signal.phrase, provenance=Provenance.VERIFIED)
        for signal in unique
    )
    confidence = max(signal.confidence for signal in signals)
    return Bundle(
        bundle_id=_bundle_id(unique),
        purpose=_describe_purpose(plans, reasons),
        plans=plans,
        shared_reasons=reasons,
        confidence=confidence,
    )


def _dedupe_signals(signals: list[_Signal]) -> list[_Signal]:
    """The distinct signals, in the canonical order."""
    seen: set[str] = set()
    unique: list[_Signal] = []
    for name in _SIGNAL_ORDER:
        for signal in signals:
            if signal.signal != name or signal.phrase in seen:
                continue
            seen.add(signal.phrase)
            unique.append(signal)
    return unique


def _bundle_id(signals: Sequence[_Signal]) -> str:
    """The bundle's id: a function of what the bundle SHARES.

    The id is a hash of the bundle's shared signals -- the dependency
    two plans wait on, the repository they both implement into, the
    plans they declare as related -- and NOT of its members.

    A bundle's membership may legitimately change: a third plan that
    waits on the same dependency belongs in the same piece of work.
    The old membership hash renamed the bundle when that happened, and
    every row carrying the id churned with it. The shared signals do
    not change when a member joins through the same thing, so the id
    survives it.

    The shared signals are also what keeps the id UNIQUE: two
    unrelated bundles may share the same KIND of signal, but they never
    share the same target, the same repository or the same related
    plan -- if they did, the union-find would have merged them into one
    bundle.
    """
    keys = sorted(
        f"{signal.signal}:{shared}" for signal in signals for shared in signal.shared
    )
    digest = hashlib.sha256("|".join(keys).encode()).hexdigest()
    return f"bundle-{digest[:12]}"


def _describe_purpose(
    plans: Sequence[str],
    reasons: Sequence[SharedReason],
) -> str:
    """One line naming the shared work.

    The reasons are ordered by the signal that produced them, so the
    line reads the same way whatever order the signals were found in.
    """
    names = [
        _describe(_signal_of(reason.reason)) for reason in _ordered_reasons(reasons)
    ]
    return f"{len(plans)} plans: {', '.join(names)}"


def _ordered_reasons(reasons: Sequence[SharedReason]) -> list[SharedReason]:
    """The distinct reasons, in the canonical signal order."""
    by_signal: dict[str, SharedReason] = {}
    for reason in reasons:
        by_signal.setdefault(_signal_of(reason.reason), reason)
    return [by_signal[signal] for signal in _SIGNAL_ORDER if signal in by_signal]


def _describe(signal: str) -> str:
    """The human phrase for a signal."""
    return _SIGNAL_PHRASES[signal]


def _signal_of(description: str) -> str:
    """The signal a rendered description came from.

    The inverse of :func:`_describe`. It matches on the phrase the
    description STARTS with, because the description carries the shared
    target after it -- "waiting on the same dependency:
    docs/plans/x.md".

    The confidence never comes from here: it travels with the signal
    itself. This is used only to ORDER the reasons.
    """
    for phrase, signal in _PHRASE_TO_SIGNAL.items():
        if description.startswith(phrase):
            return signal
    raise KeyError(f"no signal for {description!r}")


def _resolve_related(
    target: str,
    repo: str,
    qualified: Mapping[str, str],
) -> str | None:
    """The plan id a ``related_plans`` target names, if it names one.

    A target is spelled either repo-qualified -- ``akosha/docs/plans/x.md``
    -- or repo-relative, in which case it resolves inside the referring
    plan's own repo, the same convention ``blocks_on`` follows.
    """
    if target in qualified:
        return qualified[target]
    return qualified.get(f"{repo}/{target}")


def implementation_repos(fact: PlanFacts) -> tuple[str, ...]:
    """The distinct repositories the plan's requirements name.

    ``implementation_repo`` may name SEVERAL repositories, comma
    separated: a requirement implemented across the fleet is not owned
    by any one of them. The corpus spells it that way -- nine
    requirements carry ``oneiric, akosha, crackerjack, mcp-common,
    mahavishnu, session-buddy`` and one carries ``crackerjack,
    mahavishnu`` -- so the value is split on commas, each part is
    stripped, empty parts are dropped, and the result is de-duplicated.

    A part that is not a repository slug names NO repository; see
    ``_REPO_SLUG_RE`` for the rule and for why it is syntactic.

    This is the ONE implementation of the rule. It used to be
    duplicated -- once here and once in ``surfaces.py`` -- and the two
    copies had drifted into different behaviour, which is how a
    70-character composite came to be counted as one repository and a
    plan's own repository came to be published as a "sibling".

    The result is sorted, so the same plan always yields the same
    tuple.
    """
    repos: set[str] = set()
    for requirement in fact.requirements:
        raw = requirement.get("implementation_repo")
        if not isinstance(raw, str):
            continue
        for part in raw.split(","):
            slug = part.strip()
            if not slug or not _REPO_SLUG_RE.fullmatch(slug):
                continue
            repos.add(slug)
    return tuple(sorted(repos))


def _by_target(facts: list[PlanFacts]) -> dict[str, list[str]]:
    """The plans that name each raw ``blocks_on`` target."""
    out: dict[str, list[str]] = {}
    for fact in facts:
        for target in fact.blocks_on:
            out.setdefault(target, []).append(fact.plan_id)
    return out


def _by_blocker(graph: Mapping[str, list[str]]) -> dict[str, list[str]]:
    """The plans that wait on each resolved blocker."""
    out: dict[str, list[str]] = {}
    for plan_id, blockers in graph.items():
        for blocker in blockers:
            out.setdefault(blocker, []).append(plan_id)
    return out


def _by_implementation_repo(facts: list[PlanFacts]) -> dict[str, list[str]]:
    """The plans that name each **sibling** implementation repository.

    A plan's own repository is excluded: it is not a sibling of itself,
    and the phrase the reason carries would be false.
    """
    out: dict[str, list[str]] = {}
    for fact in facts:
        for repo in implementation_repos(fact):
            if repo == fact.repo:
                continue
            out.setdefault(repo, []).append(fact.plan_id)
    return out


class _UnionFind:
    """Groups of plan ids, merged as the links between them are found."""

    def __init__(self, plan_ids: Mapping[str, PlanFacts]) -> None:
        self._parent = {plan_id: plan_id for plan_id in plan_ids}

    def find(self, plan_id: str) -> str:
        """The representative of the group this plan belongs to."""
        parent = self._parent
        root = plan_id
        while parent[root] != root:
            root = parent[root]
        # Path compression: the tree stays shallow, so the walk is cheap.
        while parent[plan_id] != root:
            parent[plan_id], plan_id = root, parent[plan_id]
        return root

    def union(self, left: str, right: str) -> None:
        """Merge the groups the two plans belong to."""
        left_root = self.find(left)
        right_root = self.find(right)
        if left_root == right_root:
            return
        # The lexicographically smaller root wins, so the result does
        # not depend on the order the links were found in.
        if left_root <= right_root:
            self._parent[right_root] = left_root
        else:
            self._parent[left_root] = right_root

    def components(self) -> list[list[str]]:
        """Every group, each with its members sorted."""
        groups: dict[str, list[str]] = {}
        for plan_id in self._parent:
            groups.setdefault(self.find(plan_id), []).append(plan_id)
        return [sorted(members) for members in groups.values()]
